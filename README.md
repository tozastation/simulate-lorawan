# simulate-lorawan

**異種無線による電力効率化のためのノードのグループ構成手法のシミュレーション**（DICOMO 2020 シンポジウム）の実験環境・データ分析・論文原稿リポジトリです。

> 親リポジトリ（全4リポジトリまとめ）：[research-lorawan-heterogeneous-wireless](https://github.com/tozastation/research-lorawan-heterogeneous-wireless)

## 概要

学部研究で提案した **LoRaWAN + BLE による自律グループ化・消費電力平準化方式**を、実環境データに基づくスマートシティ応用（**ゴミ収集の IoT 化**）に適用し、ネットワークシミュレータ **ns-3** で評価しました。

愛知県東浦町が公開しているゴミステーションマップのオープンデータ（燃えるゴミ・燃えないゴミ・資源ごみの 3 系統）を用い、各ゴミステーション単位でスマートゴミ箱（3 ノード構成、計 32 ノード）のグループを模擬しています。

### システム構成と実験フィールド

| システム構成図 | 愛知県東浦町ゴミステーションと GW 配置 |
|---|---|
| ![システム構成図](dicomo2020/img/LoRaWAN.png) | ![GW配置](dicomo2020/img/lorawan_area.png) |

## シミュレーション条件

| パラメータ | 値 |
|---|---|
| ゲートウェイ数 | 1（対象限定エリア評価） |
| ノード数 | 32（各グループ 3 ノード構成） |
| 送信間隔 | 10 分 |
| LoRaWAN 設定 | ADR 有効（DR5 選択）、ペイロード 11〜242 byte |
| GL / GM ペイロード | GL: `8 byte × ノード数` / GM: `4 byte`（BLE short addr: 4 byte） |
| 想定バッテリー | 4100 mAh（屋外 LoRaWAN モジュール想定） |

### パラメータの設定根拠

- **LoRaWAN 物理・電力モデル**：ns-3 の LoRaWAN モジュール（`signetlabdei/lorawan`）付属 `energy-model-example.cc` の標準値を採用（`LogDistancePropagationLossModel` の経路損失指数 `3.76`・基準 `1 m / 7.7 dB`、供給電圧 `3.3 V`、`Tx = 28 mA` / `Rx = 11.2 mA` / `Standby = 1.4 mA` / `Sleep = 1.5 µA`、Class A・EU リージョン）。
- **送信間隔・配置・バッテリー**：送信間隔（10 分）は SORACOM の技術記事にあるスマートゴミ箱のユースケース、ノード座標は愛知県東浦町オープンデータ、GW 配置はカバレッジ約 5 km 前提の学校座標、バッテリー容量（`4100 mAh`）は Advantech WISE-4610 のスペックを参考値として採用。
- **BLE モデル・消費電流**：ns-3 標準に BLE モジュールがないため IEEE 802.15.4（`LrWpanNetDevice`）で近距離通信を代用。消費電流は市販 BLE 製品の測定論文（*Electronics* 2018）の `Rx/Tx = 3 mA` を基準にしつつ、ns-3 側の LoRaWAN 実測スケールに合わせて 1/5 に調整した `0.6 mA / packet` を採用。

## 主な実験結果（DICOMO 2020 論文より）

### 実験 1・2：従来方式 vs 単純グループ化 vs 平準化つきグループ化（1時間あたり）

| 方式 | 全体消費電力 | 標準偏差（$\sigma$） | 稼働可能日数（4100 mAh 換算） | ポイント |
|---|---:|---:|---|---|
| **従来方式（LoRaWAN 単独）** | 5.369 W | — | 全ノード **21 日** | 均一だが全体消費が大きい |
| **単純グループ化（GL 固定）** | **2.54 W** | `248817e-07` | GL: 13 日 / GM: 285 日 | 全体消費を **47% 削減**。ただし GL に負荷集中 |
| **平準化つきグループ化** | 3.657 W | **`90340e-07`** | 全ノード **43 日** | ばらつきを大幅抑制し、**交換周期を従来の約 2 倍**に延伸 |

| 従来方式（LoRaWAN 単独） | 単純グループ化 |
|---|---|
| ![従来方式の消費電力](dicomo2020/img/lorawan_energy_consumption.png) | ![単純グループ化の消費電力](dicomo2020/img/group_without_eq/group_consumption_without_eq_1_hour.png) |

### 実験 3：GL 交代頻度による比較（4時間時点）

| 交代頻度 | 全体消費電力 | 平均消費電力 | LoRaWAN 到達率 | BLE 到達率 |
|---|---:|---:|---:|---:|
| 単純グループ化（交代なし） | — | — | 100% | 100% |
| 毎回交代 | 30 W | 0.90 W | 96% | 73% |
| 送信 2 回に 1 回 | 27 W | 0.82 W | 92% | 75% |
| 送信 3 回に 1 回 | **20 W** | **0.61 W** | 93% | 71% |

- 交代頻度を緩やかにすることで平準化に伴う消費電力増加を抑制可能。
- 一方で GL 交代通知（BLE ダウンリンク）の増加に伴う BLE 衝突・到達率低下が課題として明らかになり、グループ内 BLE 通信タイミング制御が今後の課題となった。

### トポロジ・GL 交代・BLE 衝突のアニメーション可視化

4 時間シミュレーション（平準化あり）の時系列イベントログから生成したトポロジ・衝突アニメーションです。全 GM の同時送信および GL 交代通知（BLE ダウンリンク）の連射により赤 `×`（BLE 衝突・損失）が発生し、時間経過とともに稼働 GL 数が減少する様子が確認できます。

![トポロジ・GL交代・BLE衝突のアニメーション](img/topology_collision.gif)

> ローカル環境では `scripts/animate_topology.py` により、コマ送り・ホバー詳細・衝突フィルタ付きのインタラクティブ HTML 版も生成できます。

## 関連リポジトリとの関係

```mermaid
flowchart LR
    MOD["ns3-tarako-module<br/>(src/tarako: C++モジュール)"]
    SCR["ns3-tarako-scratch<br/>(scratch: 実験シナリオ & CSVログ)"]
    SIM["simulate-lorawan (本リポジトリ)<br/>Vagrant環境・Jupyter分析・DICOMO論文"]

    MOD --> SCR
    SCR -- "シミュレーションログ (CSV)" --> SIM
```

## ディレクトリ・主要ファイル構成

| パス | 内容 |
|---|---|
| `Vagrantfile`, `scripts/` | 実行環境構築スクリプト（`setup_mac.sh` 等）および可視化生成（`animate_topology.py`） |
| `img/topology_collision.gif` | トポロジ・GL 交代・BLE 衝突のアニメーション GIF |
| `docs/code_review_and_refactoring.md` | コード査読で見つかった実装上の課題・単体テスト・改善前後の検証レポート |
| `garbage_box.ipynb`, `node_vis.ipynb` | 東浦町ゴミステーション座標・ノード配置の可視化 |
| `group_vis*.ipynb` | 従来方式・単純グループ化・平準化ありの消費電力集計・グラフ生成 |
| `garbage_box_location.csv`, `grouping.csv` | ゴミステーション座標およびグループ定義データ |
| `result/` | 各シナリオのシミュレーション結果 CSV |
| `dicomo2020/` | DICOMO 2020 論文の TeX ソース・図表・PDF・参考文献 |
