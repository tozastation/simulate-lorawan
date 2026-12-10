# コード査読・リファクタリング差分レポート（macOS 再現環境構築＆実装検証）

- **実施日**：2026-12-10
- **対象リポジトリ**：
  - `ns3-tarako-module`（カスタム C++ モジュール `src/tarako`）
  - `ns3-tarako-scratch`（実行シナリオ `heterogeneous_wireless.cc` / `only_lorawan.cc`）
  - `simulate-lorawan`（macOS ネイティブ実行環境・Jupyter 分析・可視化）
- **目的**：当時の Vagrant（Ubuntu 18.04）前提の実装を Apple Silicon macOS ネイティブで再現可能にし、単体テスト追加と関数化を通じて実装の確からしさを査読・検証する。

---

## 1. 査読で見つかった実装上の課題（穴）と改善差分

| カテゴリ | 箇所 | 査読で見つかった問題（Before） | 改善内容（After） |
|---|---|---|---|
| **メモリ安全（クラッシュ）** | `ns3-tarako-module/model/tracer.cc` | `std::vector` を含む非 POD 構造体 `TarakoGroupLeaderPayload` を `memcpy` でパケット化・復元しており、macOS 上で二重解放（`SIGABRT`）が発生 | `SerializeLeaderPayload` / `DeserializeLeaderPayload` 等の明示的なバイト列シリアライズ関数へ置換（`group_node.cc`） |
| **メモリリーク** | `ns3-tarako-module/model/tracer.cc` | パケット読み出し用の `new uint8_t[...]` 3 箇所が `delete[]` コメントアウトで毎回リーク | `std::vector<uint8_t>` に統一し動的確保のリークを解消 |
| **集約バッファ管理** | `ns3-tarako-module/model/tracer.cc` (`DataIndication`) | 受信パケットをバッファへ積む前に集約判定していたため 1 通ズレがあり、さらに LoRaWAN 送信後も `buffered_packets.clear()` されず、GL 未交代時に古いバッファが毎回再送されていた | `HandleLeaderReceive` へ分離し、受信パケットを先に追加 → 集約送信後に必ず `buffered_packets.clear()` を実行 |
| **次期 GL 選出バグ** | `ns3-tarako-module/model/tracer.cc` | 次期 GL 候補リストへ GL 自身の電力を積む際、GL 自身のアドレスではなく直前受信 GM の `ble_src_addr` を誤用していた | `leader_node.ble_network_addr` を正しく登録（`BuildAggregatedPayloadAndCandidates`） |
| **フラグ未反映** | `ns3-tarako-module/model/tracer.cc` / `heterogeneous_wireless.cc` | `EnableEqualization` がログファイル名分岐にしか使われておらず、`false` でも GL 交代が走っていた（かつ `TarakoNodeData` の同フラグが未初期化） | `AssignGroupRole` で `EnableGrouping` / `EnableEqualization` を明示設定し、`HandleLeaderReceive` で `EnableEqualization` を参照 |
| **BLE 計測・係数ズレ** | `tracer.cc` / `heterogeneous_wireless.cc` | GL の BLE 受信・ダウンリンク送信が未カウント。さらに BLE 電力係数が GL 選出時（`0.003`）と CSV 集計時（`0.0006`）で 5 倍ズレていた | GL の BLE RX/TX をカウントし、`TarakoConst::BLE_TX/RX_ENERGY_PER_PACKET` と `CalcBleEnergy` / `CalcTotalNodeEnergy` に統一 |
| **NS 受信デコード** | `ns3-tarako-module/model/tracer.cc` | `node_status == group_member` で集約パケット判定していたため、GL が交代しない場合に `only_lorawan` 側へ誤分岐していた | `node.EnableGrouping && !node.group_node_addrs.empty()` で判定 |
| **CSV パース欠損** | `ns3-tarako-module/model/util.cc`, `csv.cc` | ヘッダなし CSV（`test_copy.csv`, `grouping.csv`）の 0 行目を無条件スキップし先頭ステーション `GS002`（3 ノード）およびペア `GS003,GS025` が欠落。また `v.erase(v.size()-1)` が LF 行で末尾文字を破壊 | `Csv::getCsv` で `\r` のみ除去、`GetGarbageBox` でヘッダ有無を自動判定、`GetPairGarbageBox` を 0 行目から安全にパース |
| **ユーティリティ判定** | `ns3-tarako-module/model/util.cc` | `IsMultipleNode` が `count > 0`（1 ノードでも `true`）、`GetNextGroupLeader` が空入力で例外終了 | `count > 1` へ修正、空入力ガード追加 |
| **従来シナリオ実行不能** | `ns3-tarako-scratch/only_lorawan/only_lorawan.cc` | 未実装リージョン `AS923MHz` 指定・`"○"` のみ判定による 0 ノード化・`unordered_map` の rehash によるダングリングポインタで `SIGSEGV` | `EU` リージョン・`"1"`/`"○"` 両対応・`reserve()` 追加 |
| **環境依存パス＆未引数化** | `heterogeneous_wireless.cc` / `*.ipynb` | `/home/vagrant/...` や `/Users/tozastation/workspace/...` がハードコード、実験条件切替に毎回リコンパイルが必要 | 相対パス化＋`ns3::CommandLine` 引数化（`--grouping`, `--pairing`, `--equalization`, `--hours`, `--outputDir` 等） |

---

## 2. 追加した単体テスト（`TestSuite tarako`）

`ns-3.30.1` のテストランナー（`python3 ./test.py -s tarako`）を有効化し、`ns3-tarako-module/test/tarako-test-suite.cc` に 8 つの単体テストを追加して全 PASS を確認しました。

1. `GarbageBoxStatusTestCase`：`EMPTY` → `FILLED` → `FULL` の状態遷移とリセット
2. `IsMultipleNodeTestCase`：0 / 1 / 2 / 3 種別での複数ノード判定（`count > 1`）
3. `LeaderSelectionTestCase`：`GetFirstLeader` / `GetNextGroupLeader`（空入力含む）
4. `CsvAndUtilParseTestCase`：CRLF/LF・ヘッダあり/なし CSV・`GS002`/`GS003,GS025` の欠落防止
5. `PayloadCodecTestCase`：Leader / Member / Downlink ペイロードの往復シリアライズ＆破損長ガード
6. `EnergyCalculationTestCase`：BLE TX/RX および総消費電力の統一計算
7. `LeaderAggregationAndEqualizationTestCase`：バッファ蓄積・送信後クリア・BLE カウント・`EnableEqualization` ON/OFF の挙動
8. `MemberDownlinkTransitionTestCase`：ダウンリンク受信時の GL 昇格および他 GM の `leader_node_addr` 更新

---

## 3. 修正後の検証結果（4 時間・36 ノード比較）

バグ修正後（先頭 `GS002` の 3 ノード復活により 36 ノード）の 3 方式比較結果です。

| 方式 | ノード数 | 合計消費電力 | 平均 | 標準偏差（$\sigma$） | LoRaWAN | BLE |
|---|---:|---:|---:|---:|---:|---:|
| **1. LoRaWAN 単独**（`--grouping=false`） | 36 | 7.2472 | 0.2013 | 0.000000 | 7.2472 | 0.0000 |
| **2. 単純グループ化**（`--grouping=true --equalization=false`） | 36 | 2.3023 | 0.0640 | 0.088760 | 1.7305 | 0.5718 |
| **3. 平準化つきグループ化**（`--grouping=true --equalization=true`） | 36 | 1.7443 | 0.0485 | **0.039031** | 1.0195 | 0.7248 |

### 結論の妥当性と残存する研究課題（イベントログ可視化より）
- **省電力効果は維持されている**：単純グループ化で全体消費電力を約 **68% 削減**。平準化が正常に回り続けたグループ（例：`00:0a / 00:0b / 00:0c`）では 3 台が均等に GL を交代し、1 台あたり最大消費電力を従来方式 `0.2013` → `0.1248`（約 38% 削減）まで抑えつつ平準化できた。
- **残存課題（BLE 衝突による GL 不在）**：時系列イベントログ（`*_events.csv`）およびアニメーション（`img/topology_collision.gif`）の解析により、以下の現象が定量的に可視化された。
  - 4 時間実行で BLE 送信 832 通のうち **491 通（59.0%）が衝突・損失**（GM 送信 460 通、GL 交代通知 31 通）。
  - 全 27 台の GM が `t = 60.0s` に同時起動・送信していること、および GL が全メンバーへ同時刻にダウンリンクを連射していることが主因。
  - その結果、旧 GL が 24 回降格したのに対して新 GL の昇格は 18 回にとどまり、一部グループで「GL 不在（全員 GM のまま沈黙）」が発生した。
- **次の改善候補**：GM の初期送信ジッタ付与と GL ダウンリンクの送信タイミングずらし（数十 ms オフセット）を導入し、衝突解消後の純粋な平準化性能を再評価する。

---

## 4. C++ / ns-3 お作法リファクタリング＆メートル座標変換後の追検証（3 方式 × 3 試行）

第 1 弾のバグ修正に続き、C++ および ns-3 の標準設計に沿った全面リファクタリングを実施しました（関連 PR：`ns3-tarako-module#1`, `ns3-tarako-scratch#10`、コーディング規約：`ns3-tarako-module/doc/cpp_and_ns3_guidelines.md`）。

### 主な設計改善
- **`TarakoApplication` (`ns3::Application`) & `TarakoHelper`**：生ポインタ＋フリー関数駆動を廃止し、`TypeId` / `Attribute` / `DoDispose()` によるライフサイクル管理へ移行。
- **`ns3::Header` 派生クラス群**：全ペイロードを `Buffer::Iterator`（ネットワークバイトオーダ）で直列化。
- **`UniformRandomVariable` + `RngSeedManager::SetRun`**：`std::random_device` を廃止し、同一 `--run` での完全再現性と複数試行を両立。
- **`TracedCallback ("SimEvent")`**：モジュール内のグローバル状態 `g_sim_events` を廃止。
- **緯度・経度 → メートル直交座標（ECEF）変換**：`GeographicPositions::GeographicToCartesianCoordinates`（`TarakoUtil::GeographicToCartesian`）を導入し、同一ステーション内の複数ノードを `1.0 m` オフセットに修正（可視化ログ用の `pos_x, pos_y` は元の緯度・経度を維持）。
- **単体テスト拡充**：`TestSuite tarako` を **9 ケース全 PASS** に拡充（Header 往復・乱数再現性・`TarakoApplication`・`LoadPairMap`・`std::runtime_error`・座標距離検証）。

### 3 方式 × 3 試行（`--run=1, 2, 3`、4 時間・36 ノード）の比較結果

| 方式 | Run | 合計電力 | 平均電力 | 標準偏差（$\sigma$） | 最大電力 | LoRa 電力 | BLE 電力 | LoRa TX | BLE TX | BLE RX | GL→GM | GM→GL |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **1. LoRaWAN 単独** | 1 | 7.2472 | 0.2013 | 0.000000 | 0.2013 | 7.2472 | 0.0000 | 864 | 0 | 0 | 0 | 0 |
| **1. LoRaWAN 単独** | 2 | 7.2472 | 0.2013 | 0.000000 | 0.2013 | 7.2472 | 0.0000 | 864 | 0 | 0 | 0 | 0 |
| **1. LoRaWAN 単独** | 3 | 7.2472 | 0.2013 | 0.000000 | 0.2013 | 7.2472 | 0.0000 | 864 | 0 | 0 | 0 | 0 |
| **2. 単純グループ化**（GL 固定） | 1 | 3.0927 | 0.0859 | 0.130866 | 0.4377 | 2.3667 | 0.7260 | 193 | 648 | 562 | 0 | 0 |
| **2. 単純グループ化**（GL 固定） | 2 | 3.1096 | 0.0864 | 0.131226 | 0.4377 | 2.3818 | 0.7278 | 194 | 648 | 565 | 0 | 0 |
| **2. 単純グループ化**（GL 固定） | 3 | 3.0984 | 0.0861 | 0.130961 | 0.4416 | 2.3670 | 0.7314 | 194 | 648 | 571 | 0 | 0 |
| **3. 平準化つきグループ化** | 1 | 4.5297 | 0.1258 | 0.045608 | 0.2023 | 3.4641 | 1.0656 | 183 | 957 | 819 | **94** | **94** |
| **3. 平準化つきグループ化** | 2 | 4.3784 | 0.1216 | 0.046082 | 0.2023 | 3.3350 | 1.0434 | 178 | 941 | 798 | **91** | **91** |
| **3. 平準化つきグループ化** | 3 | 4.4992 | 0.1250 | 0.044807 | 0.2023 | 3.4408 | 1.0584 | 177 | 954 | 810 | **92** | **92** |

### メートル座標変換による顕著な改善（Before → After：`group_with_eq` Run 1）

| 指標 | 変換前（緯度経度をそのまま使用） | 変換後（`GeographicToCartesian`） |
|---|---:|---:|
| **BLE 衝突・ドロップ率** | 59.0%（491 / 832 通） | **15.3%**（146 / 957 通） |
| **GL 降格 vs 新 GL 昇格** | 24 回 vs 18 回（GL 不在発生） | **94 回 vs 94 回（GL 不在ゼロ）** |
| **最大電力（vs GL 固定）** | — | 0.4377 → **0.2023**（約 54% 削減） |
| **標準偏差 $\sigma$（vs GL 固定）** | 0.0888 → 0.0390 | 0.1309 → **0.0456**（約 65% 削減） |

- 修正前は全 36 ノードが数 cm 以内に密集した扱いになり、別ステーション同士の BLE 通信まで干渉していましたが、メートル座標変換により離れたステーション間の干渉が解消されました。
- 更新版アニメーション GIF（`img/topology_collision.gif`、330 KB、24 フレーム、`ble_tx_ok=811 / ble_tx_drop=146 / role_gl=94 / role_gm=94`）を生成し、親リポジトリ `assets/topology_collision.gif` と同期済みです。
- 残存する 15.3% のドロップは同一ステーション内の同時刻送信（`t = 60s` 同時起動・ダウンリンク連射）によるものであり、送信ジッタ導入でさらなる改善が見込めます。

---

## 5. 自治体スケール（東浦町 381 ステーション・901 ノード）＆実建物減衰モデルの比較検証

小規模（14 ステーション・36 ノード）の検証に続き、東浦町オープンデータ全件（`garbage_station.csv`：**381 ステーション / 901 ノード**、東西 5.70 km × 南北 6.80 km、4 GW、半径 50 m 自動ペアリング、30 秒初期ジッタ）と、国土地理院ベクトルタイル（`experimental_bvmap` `z=16`・70 タイル）から抽出した実建物データ（39,147 棟のうちステーション近傍 40 m 以内・非重複 AABB **4,044 棟**）を用いて検証しました。

### 5.1 自治体スケール 4 時間ベースライン（建物減衰なし・`--run=1`）

| 指標 | 1. LoRaWAN 単独（基準） | 2. 単純グループ化（GL 固定） | 3. 平準化つきグループ化（提案方式） |
|---|---:|---:|---:|
| **総消費電力** | 225.2307 J | 128.0275 J（**−97.20 J / −43.2%**） | 169.2068 J（**−56.02 J / −24.9%**） |
| **1 ノード平均電力** | 0.2500 J | 0.1421 J（**−43.2%**） | 0.1878 J（**−24.9%**） |
| **標準偏差 $\sigma$（ばらつき）** | 0.1125 | 0.1779（+58.1% 悪化） | **0.0782**（基準比 **−30.5%** / GL 固定比 **−56.0%**） |
| **最大消費電力（最悪ノード）** | 0.6764 J | 1.0748 J（+58.9% 悪化） | 0.7447 J（基準比 +10.1% / GL 固定比 **−30.7%**） |
| **LoRaWAN 送信回数** | 21,624 回 | 8,050 回（**−62.8%**） | **7,828 回**（**−63.8%**） |
| **BLE 送信 / ドロップ率** | 0 回 / — | 13,536 回 / **0.3%** | 21,196 回 / **2.3%** |
| **GL 降格 → 新 GL 昇格** | — | — | **2,913 → 2,910**（99.9% 成功） |

### 5.2 建物減衰なし (`ideal`) vs 実建物 4,044 棟＋空間相関シャドウイング (`realistic`)（901 ノード・4 GW・2 時間）

`--realisticChannel=true` では、ENU 局所平面直交座標上に国土地理院の実建物 4,044 棟を `ns3::Building` + `BuildingsHelper` で配置し、LoRaWAN チャネルに `CorrelatedShadowingPropagationLossModel` → `BuildingPenetrationLoss`、BLE チャネルに住宅街向け経路損失指数 `3.2` + `CorrelatedShadowingPropagationLossModel` を適用しています。

| チャネル | 方式 | 総電力（vs 基準） | 平均電力 | 標準偏差 $\sigma$（vs 基準 / vs GL固定） | 最大電力（vs 基準） | LoRa TX（vs 基準） | BLE ドロップ率 | GL→GM / GM→GL |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`ideal`** | LoRaWAN 単独 | 108.6796 J | 0.1206 J | 0.06916 | 0.4777 J | 10,812 | — | — |
| **`ideal`** | 単純グループ化 | 61.2248 J（**−47.45 J / −43.7%**） | 0.0680 J | 0.08911（+28.8%） | 0.5152 J（+7.9%） | 4,024（**−62.8%**） | 0.3% | 0 / 0 |
| **`ideal`** | **平準化つき** | 79.1732 J（**−29.51 J / −27.1%**） | 0.0879 J | **0.04768**（**−31.1%** / **−46.5%**） | **0.4353 J**（**−8.9%**） | **3,943**（**−63.5%**） | 2.3% | 1,621 / 1,620 |
| **`realistic`** | LoRaWAN 単独 | 107.7979 J | 0.1196 J | 0.06975 | 0.4803 J | 10,812 | — | — |
| **`realistic`** | 単純グループ化 | 59.7683 J（**−48.03 J / −44.6%**） | 0.0663 J | 0.08453（+21.2%） | 0.4944 J（+2.9%） | 4,024（**−62.8%**） | 0.3% | 0 / 0 |
| **`realistic`** | **平準化つき** | 78.4835 J（**−29.31 J / −27.2%**） | 0.0871 J | **0.04940**（**−29.2%** / **−41.6%**） | **0.4757 J**（**−1.0%**） | **3,960**（**−63.4%**） | **1.7%** | **1,624 / 1,624** |

### 考察
- **実建物減衰環境でも提案方式の有効性が維持される**：総消費電力を **−27.2%**（−29.31 J）、LoRaWAN 送信回数を **−63.4%** 削減しながら、消費電力のばらつき（$\sigma$）を基準比 **−29.2%**（GL 固定比 **−41.6%**）まで平準化できました。
- **建物遮蔽による近距離干渉の抑制（空間再利用）**：`realistic` では住宅街向けの経路損失指数 `3.2`＋シャドウイングにより遠方グループからの BLE 干渉が減衰したことで、BLE ドロップ率が `2.3% → 1.7%` へ下がり、GL 交代は **1,624 / 1,624（100.0%）** 成功しました。
- **航空写真マップ可視化**：東浦町全域 901 ノード・4 GW のアニメーション GIF を `img/topology_901nodes_aerial.gif`（743 KB、国土地理院シームレス空中写真背景）として生成し、親リポジトリ `assets/topology_901nodes_aerial.gif` と同期済みです。
