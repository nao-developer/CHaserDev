# Third-Party Notices / 第三者ライセンス情報

## Bundled font / 同梱フォント

The included [Exo 2 Black Italic font](./static/fonts/Exo2-BlackItalic.ttf) is copyright 2013 The Exo 2 Project Authors and is distributed under the SIL Open Font License 1.1 (`OFL-1.1`). Preserve the [copyright notice and license](./static/fonts/Exo2-OFL.txt) when redistributing the font. The license permits bundling and commercial redistribution with software and prohibits sale of the font by itself.

同梱の Exo 2 Black Italic フォントには SIL Open Font License 1.1 が適用されます。フォントを再配布する場合は、同梱の著作権表示とライセンス全文を保持してください。ソフトウェアとの同梱および商用での再配布は可能ですが、フォント単体での販売は認められていません。

## Runtime dependencies / 実行時の依存ライブラリ

These libraries are installed separately through `requirements.txt` and retain their own licenses. FastAPI installs Pydantic as a dependency, and CHaser Dev uses Pydantic directly.

以下のライブラリは `requirements.txt` を使って別途インストールされ、それぞれのライセンスが適用されます。Pydantic は FastAPI の依存関係としてインストールされ、CHaser Dev からも直接利用されます。

| Library / ライブラリ | License / ライセンス | Upstream notice / 配布元のライセンス |
| --- | --- | --- |
| FastAPI | `MIT` | [LICENSE](https://github.com/fastapi/fastapi/blob/master/LICENSE) |
| Pydantic | `MIT` | [LICENSE](https://github.com/pydantic/pydantic/blob/main/LICENSE) |
| Uvicorn | `BSD-3-Clause` | [LICENSE.md](https://github.com/Kludex/uvicorn/blob/main/LICENSE.md) |
| websockets | `BSD-3-Clause` | [LICENSE](https://github.com/python-websockets/websockets/blob/main/LICENSE) |
