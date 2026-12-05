# CHaser Dev

CHaser向けに作成したPythonプログラムを、自分の端末で実行し、ブラウザから動作確認するアプリです。
開発モードでは1つ、対戦モードではCOOL・HOTの2つのプログラムを実行できます。

自分のプログラムを動かすには、UTF-8の `.py` ファイルを用意してください。

## 必要な環境

- Windows 11 または macOS
- Python 3.12以上
- Webブラウザ
- 初回の依存ライブラリ導入時にインターネット接続

Node.js、レンタルサーバー、GitHub Pagesは不要です。

## ZIPの取得と展開

1. GitHubの公開リポジトリを開き、「Code」から「Download ZIP」を選びます。Releasesに配布用の `CHaserDev-public.zip` がある場合は、そちらも利用できます。
2. ダウンロードしたZIPを、書き込み可能なフォルダーにすべて展開します。
3. 展開したフォルダーのうち、`app.py` と `requirements.txt` がある場所をターミナルで開き、以下のOS別コマンドを実行します。

## Windowsで起動

PowerShellで実行します。`python --version` が3.12以上であることを確認してください。
仮想環境を有効化する操作は不要です。

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

`python` が見つからない場合は、PythonのインストールとPATH設定を確認してください。
Python Launcherが利用できる場合は、最初の2コマンドで `python` の代わりに `py -3` も使えます。

## macOSで起動

ターミナルで実行します。`python3 --version` が3.12以上であることを確認してください。

```bash
python3 --version
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

## ブラウザで開く

ターミナルに `Uvicorn running on http://127.0.0.1:8000` が表示されたら、そのまま次のURLへアクセスします。

```text
http://127.0.0.1:8000
```

接続先は自分の端末内（localhost）です。`localhost` の名前解決で接続できない場合も、上記URLを使用してください。
終了するときは、起動したターミナルで `Ctrl+C` を押します。

次回以降は依存ライブラリの導入を繰り返す必要はありません。
`app.py` のあるフォルダーで、Windowsでは `.\.venv\Scripts\python.exe app.py`、macOSでは `.venv/bin/python app.py` を実行します。

## 使い方

### 動作確認

- サーバーを起動すると、既定マップが表示され、ログとプログラム名は空の初期状態です。プレイヤー用の `.py` は各自で用意してください。このREADMEにある操作APIのコード例を `.py` にして試せます。
- 開発モードでは、COOLの「プログラム読込」で `.py` を1本選ぶと、ゲーム開始とステップ実行が有効になります。
- 対戦モードでは、COOL・HOTそれぞれの「プログラム読込」で `.py` を選びます。COOLが先攻で、COOL・HOTが1回ずつ行動すると1ターン進みます。
- 「ゲーム開始」で連続実行します。「一時停止」「ゲーム再開」で途中から止めたり続けたりできます。「ステップ実行」は開始前または一時停止中に使えます。開発モードでは操作APIの呼び出し1回分、対戦モードでは手番側の行動1回分を進めます。
- 盤面、ターン数、キャラクターの位置、取得アイテム数と得点を確認できます。対戦の終了時には勝者または引き分けを表示します。「標準出力」「エラー」「行動履歴」の各タブを切り替え、「ログ保存」で表示中のログを書き出せます。
- 「ゲーム終了」で実行を止め、マップを初期配置に戻します。読み込んだプログラムはそのまま使えます。
- ブラウザの再読み込みや別タブでも、稼働中の同じサーバーの状態が表示されます。初期状態から確認するときは、起動中のサーバーをターミナルで終了し、展開したフォルダーで `app.py` を起動してください。

### マップ作成

- 盤面は横15マス・縦17マスです。「新規作成」または「マップデータ読み込み」で編集を始め、床・キャラ・ブロック・アイテムを選んでマスに配置します。HOTの開始位置はCOOLの開始位置から点対称に配置されます。
- 「ランダムマップ生成」は、連続したアイテムと離れたアイテムを点対称に配置するパターンCで作成します。中央にアイテムがあり、初期盤面では両者の開始位置から全アイテムに到達できます。アイテム数は7〜251の奇数（初期値33）、ブロック数は2〜246の偶数（初期値30）で、合計は253以下です。開始位置や個数の条件によっては生成できません。
- 「マップデータ書き出し」で編集盤面をJSONファイルに保存できます。「画面マップへ反映」で開発・対戦の両モードに適用し、次回起動時のマップ `maps/default.json` にも保存します。
- JSONの `map_data` は上から17行、各行は左から15列です。値は `0` が床、`1` がブロック、`2` がアイテム、`3` がCOOL開始位置、`4` がHOT開始位置です。JSONを手で作る場合は、画面で書き出したファイルをひな形にしてください。

## Python操作API

利用者プログラムで `import chaser` を行い、`player = chaser.Chaser()` で操作を始めます。ファイルは画面の「プログラム読込」から実行します。

| 関数・メソッド | 動作と戻り値 |
|---|---|
| `get_ready()` | 現在地を中心とする3×3の情報を返します。行動の前に呼びます。 |
| `walk(direction)` | 指定方向に1マス移動し、移動後の現在地を中心とする3×3の情報を返します。 |
| `look(direction)` | 指定方向へ2マス先を中心とする3×3の情報を返します。位置は変わりません。 |
| `search(direction)` | 指定方向の1〜9マス先を、近い順に返します。位置は変わりません。 |
| `put(direction)` | 指定方向の隣接マスへブロックを置き、現在地を中心とする3×3の情報を返します。 |
| `player.is_connected` | `Chaser` インスタンスの接続状態です。行動後にも確認して、終了時にループを抜けます。 |

`direction` は `"up"`、`"right"`、`"down"`、`"left"` のいずれかです。引数の代わりに、各操作の方向別メソッドも使えます。

| 操作 | 方向別メソッド |
|---|---|
| 移動 | `walk_up()`、`walk_right()`、`walk_down()`、`walk_left()` |
| 近くを観測 | `look_up()`、`look_right()`、`look_down()`、`look_left()` |
| 直線上を観測 | `search_up()`、`search_right()`、`search_down()`、`search_left()` |
| ブロック配置 | `put_up()`、`put_right()`、`put_down()`、`put_left()` |

各手番は `get_ready()`、続けて `walk`・`look`・`search`・`put` のいずれか1回です。`get_ready()` はターンを消費せず、観測の `look` と `search` も1行動として数えます。インスタンスの代わりに `chaser.get_ready()` や `chaser.walk_up()` のようなモジュール関数も使えます。

### 返り値の見方

操作の返り値は9個の整数が入ったリストです。3×3の結果は、上の行から左→右の順に並びます。`search` の添字は距離順です。

```text
3×3の添字    0  1  2
            3  4  5
            6  7  8
```

API値は `0` が床、`1` がキャラクター、`2` がブロックまたは盤面外、`3` がアイテムです。`get_ready()`・`walk()`・`put()` の中央 `values[4]` は、開発モードで自分を示す `1` になります。対戦では通常 `0` で、相手と同じマスにいる場合は `1` になります。上記のAPI値とマップJSONの値は別の対応表です。

```python
import chaser

player = chaser.Chaser()
view = player.get_ready()
if player.is_connected:
    if view[1] in (0, 3):
        player.walk_up()
    else:
        player.look_up()
```

### ゲーム中の判定

- アイテムのマスに移動すると取得でき、移動前のマスにブロックが残ります。ブロックや盤面外への移動、上下左右の閉塞は敗北または自滅になります。
- アイテムのマスに `put` すると、アイテムはブロックに置き換わります。取得数は増えません。盤面外への `put` は開発モードでは自滅、対戦モードでは盤面が変わらず1行動を消費します。
- 開発モードではアイテム1個につき3点で、全アイテムの取得で終了します。上限は100行動です。
- 対戦モードでは相手のマスへの `put` や相手の四方閉塞で勝利します。盤面上のアイテムが0個になった場合、またはターン上限に達した場合は、取得数の多い側が勝利し、同数なら引き分けです。対戦で表示する得点は取得数と同じです。

## 安全な利用のために

- 読み込んだPythonは、利用者自身の端末で通常のPythonプログラムとして実行されます。
- アプリはサンドボックスではありません。Pythonは利用者権限でファイル操作や通信ができるため、信頼できないプログラムは実行しないでください。
- 対戦相手のPythonにも同じ権限があります。仮想環境 `.venv` は、安全な実行用の隔離環境ではありません。
- 管理者・root権限で起動しないでください。
- `127.0.0.1` 限定の起動設定を変更せず、ポート開放や外部公開トンネルを使用しないでください。
- 本アプリをインターネット公開サーバーとして利用しないでください。ローカル利用向けであり、実行コードの隔離や外部サイトからの操作に対する完全な保護は備えていません。
- アプリが応答しなくなった場合は、ターミナルで `Ctrl+C` を押してください。子Pythonプロセスが残った場合は、他の作業用プロセスと区別してOSのプロセス管理画面から停止してください。

## 更新

起動中のサーバーを `Ctrl+C` で終了し、必要なマップをJSONで書き出してバックアップしてください。
新しいZIPを別フォルダーへ展開し、OS別の起動手順を実行します。以前のマップを使う場合は、書き出したJSONを「マップデータ読み込み」で開き、「画面マップへ反映」を押します。

## 起動できない場合

- Pythonが3.12未満の場合は、3.12以上のPythonで仮想環境を作成し直してください。
- `ModuleNotFoundError` が出る場合は、起動に使用する仮想環境のPythonで依存ライブラリを導入したか確認してください。
- 8000番ポートが使用中の場合は、新しいサーバーの起動に失敗します。以前起動したCHaser Devなどを停止してから起動してください。
- 起動後に操作できない場合は、サーバーを再起動し、ブラウザを再読み込みしてください。

## Support and Contributions / サポートおよびコントリビューションについて

### English

This repository is maintained by the author for software distribution.

This project is provided as-is, without warranty or support.

The following are not accepted:

- Bug reports
- Feature requests
- Improvement suggestions
- Pull requests and external contributions
- Questions and inquiries
- Technical support requests
- Vulnerability reports

All development and maintenance decisions are made solely at the author's discretion. There is no commitment to provide updates, bug fixes, security patches, or ongoing maintenance.

You are free to use, modify, fork, and redistribute this software in accordance with the MIT License.

### 日本語

このリポジトリはソフトウェアの配布を目的として、作者が管理しています。

本プロジェクトは現状有姿（AS-IS）で提供され、動作保証およびサポートは一切行いません。

以下の事項は受け付けません。

- バグ報告
- 機能追加要望
- 改善提案
- プルリクエストおよび外部からのコントリビューション
- 質問およびお問い合わせ
- 技術サポートの依頼
- 脆弱性報告

本プロジェクトの開発および保守は、すべて作者自身の判断に基づいて行われます。アップデート、バグ修正、セキュリティパッチ、継続的なメンテナンスの提供を保証するものではありません。

MIT Licenseの範囲内で、自由に利用・改変・フォーク・再配布していただけます。

## License / ライセンス

This project is licensed under the MIT License. See [LICENSE](./LICENSE) for details.

本プロジェクトはMIT Licenseに基づいて公開されています。詳細は[LICENSE](./LICENSE)をご参照ください。

See [Third-party notices](./THIRD_PARTY_NOTICES.md) for the bundled font and runtime dependencies.

同梱フォントと実行時の依存ライブラリについては、[第三者ライセンス情報](./THIRD_PARTY_NOTICES.md)をご参照ください。
