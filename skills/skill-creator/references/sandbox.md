# 文脈を持ち込まない試行の箱

`scripts/sandbox.py` は、渡したリポジトリのコピーとスキルだけを持つ Claude Code を Docker の中で起動する。このセッションの AGENTS.md、CLAUDE.md、memory、インストール済みのスキル、過去のトランスクリプトは箱の中から見えない。

## 箱を使うのは文脈で結果が変わる試行だけ

同じセッションの Subagent は、起動時に AGENTS.md、CLAUDE.md、memory の索引を受け取る。それはツール呼び出しの記録に現れないので、後から漏れを確かめられない。次のような試行は箱で行う。

- ナレッジを読む、書く、測るスキル。AGENTS.md や `knowledge/` が文脈にあるかどうかで結果が変わる。
- ドキュメントを外したコピーから再生成させる試行。外したはずの内容が文脈から入る。
- 他のスキルとの振り分けを試す試行。インストール済みのスキルの description が振り分けを変える。

それ以外の試行は Subagent で足りる。箱は初回にイメージを作るので数分かかり、Docker が無い環境では動かない。

## トークンは利用者に作ってもらう

- `claude setup-token` でトークン（有効期間 1 年）を作る。ブラウザでの承認が要るので、コマンドを示して利用者に実行を頼む。
- トークンは `CLAUDE_CODE_OAUTH_TOKEN=<トークン>` の 1 行の env ファイルに保存してもらい、設定の `token_file` で渡す。会話に貼らせず、リポジトリにも置かない。漏れると、利用者のプランでモデルを呼ばれる。
- トークンのスコープは推論だけなので、箱の中からコネクタや Remote Control は使えない。

## 設定には試行に見せるものだけを書く

```json
{
  "repo": "../target-repo",
  "exclude": ["AGENTS.md", "CLAUDE.md", "knowledge/"],
  "skills": ["../skills/knowledge-maintenance"],
  "prompt": "このリポジトリのドキュメントのスコアを出して",
  "token_file": "~/.config/claude-sandbox/token.env",
  "out": "./out/trial-1"
}
```

- `repo` の HEAD の木が、`exclude` を除いて、履歴の無い新しいリポジトリとして `/work` に入る。試行に見せない文書は `exclude` に書く。作業ツリーの未コミットの変更は入らない。
- `skills` には、試すスキルと、それが呼ぶスキルだけを書く。
- 外への通信は `allow` のホストだけに絞られ、既定は `api.anthropic.com` だけである。スキルが要るとき（gh を使うスキルの `github.com` など）だけ足す。Web に出られると、外した文書を検索で取り戻せる。
- モデルや権限モードを揃えたいときは `args` で渡す（`["--model", "opus"]` など）。渡さなければ、設定を置かない Claude Code の既定で動く。
- 項目の一覧は `python3 <このスキルのディレクトリ>/scripts/sandbox.py --help` で出る。

## 実行して out を読む

```
python3 <このスキルのディレクトリ>/scripts/sandbox.py run CONFIG
```

最後の応答が標準出力に出る。`out` には、セッションが書き換えた後のコピー（`work/`）、トランスクリプト（`transcripts/`）、stream-json の出力（`events.jsonl`）、最後の応答（`result.md`）が残る。
終了コードが 1 なら `events.jsonl` の末尾を読み、2 なら設定を直す。3 は Docker が無いか使えないことを示すので、利用者に伝え、Subagent で行う場合は文脈が漏れうることを結果に添える。

対話モードの試行は次のように操作する。`start` が出力する名前を以後のコマンドに渡し、終わったら必ず `stop` する。`stop` しないとコンテナが残り、トランスクリプトも回収されない。

```
python3 <このスキルのディレクトリ>/scripts/sandbox.py start CONFIG
python3 <このスキルのディレクトリ>/scripts/sandbox.py screen NAME
python3 <このスキルのディレクトリ>/scripts/sandbox.py send NAME "依頼文"
python3 <このスキルのディレクトリ>/scripts/sandbox.py keys NAME Down Enter
python3 <このスキルのディレクトリ>/scripts/sandbox.py stop NAME
```

- 応答は `screen` を数秒おきに読み、入力欄（`❯`）が空で戻ったら終わったとみなす。
- AskUserQuestion の選択肢は `keys` の `Down` と `Enter` で選ぶ。
- 初回の画面（テーマ、注意事項、フォルダの信頼）は、箱が設定を用意して飛ばす。

## 箱が取り除けないものは結果に添える

- 組織のリモート設定と利用制限は、起動時に取得されて箱の中にも効く。
- Claude Code に同梱のスキルは、`skills` に書かなくても使える。
- 公開リポジトリでは、モデルが元の文書を記憶している可能性が残る。
- 箱は `/work` に入れたものを読ませないことはできない。見せたくないものは `exclude` に書く。

トランスクリプトのツール呼び出し（読んだパス、シェルのコマンド）を読めば、試行が何を見たかを確かめられる。

## 後片付け

読み終えたら `out` を消す。イメージ（`skill-sandbox:<ハッシュ>`）は次の試行で使い回すので残してよい。
