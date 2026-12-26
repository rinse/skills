---
type: Convention
title: ツール検出とフォールバック
description: 依存ツールを検出し、未導入なら導入を提案し、「未導入」と「対象外」を区別し、GitHub MCP へフォールバックする本リポジトリ共通の前提処理。
tags: [tooling, github, mcp, guards]
timestamp: 2026-12-27T00:00:00Z
---

外部ツール（主に `gh`）に依存するスキルが共通して持つ、前提確認とフォールバックの作法。

# 依存ツールはまず検出する

作用の前に、依存ツール（`gh` など）があるかを確かめる。SKILL.md には必要なツールの名前を書き、有無を確かめるコマンドは書かない。

# 未導入なら「導入するか」を尋ねる ── 黙って失敗しない

依存ツールが無い場合、エラーで止めず**導入を提案する**。希望すれば実行環境に合った方法で導入して続行、希望しなければその操作を見送る。SKILL.md には「無ければ導入を提案する」の一行だけを書き、導入手順は書かない（手順が非自明なものは `references/` に分ける）。

# 「未導入 ≠ 対象外」を混同しない

依存ツールの不在と適用範囲の外は、その後の動きが違うので、SKILL.md でも別々に書く。

- 「`gh` が無い」＝ 依存ツールが未導入 → 導入を提案する。
- 「GitHub リポジトリでない」＝ そもそもこのスキルの**適用範囲外**（別ホストのリモート、リモート未設定、ローカル変更のみ等）→ 何もせず対象外と伝えて終了する。

`gh-review` ではさらに「GitHub リポジトリだが現在ブランチに PR が無い」場合も区別し、黙って止まらず**どの PR か尋ねる**。状況の取り違えで誤動作しないよう、状態を細かく場合分けするのが法則。

# GitHub MCP へのフォールバック

`gh` が使えず GitHub MCP が利用できる環境では、MCP の対応ツールで同じことを行う。各 gh スキルは前提の一行（「GitHub MCP があればそれで代替してよい」）でこれを示し、対応するツールの使い方は書かない。`gh-init` だけは、MCP で作っても `origin` が登録されないので、登録のしかたを添えている。[^kh-gh-init-mcp-origin]
**方針（合成・確認・push 委譲など）は MCP でも変えない**。Claude Code はネットワーク・コマンド実行が可能な環境であることが前提（[ランタイムと配布](/agent-skills/runtime-and-distribution.md)）。

# 壊れやすいペイロードはファイル経由で渡す

コメントや本文など複雑な文字列をコマンドラインに直書きするとシェルのエスケープで壊れる。**ファイルに書き出して渡し、後で片付ける**のが共通手法。

- `create-issue` / `gh-pr-create`: `--body-file`
- `gh-review`: JSON を作って `--input`
- `gh-release`: `--notes-file`

一時ファイルは**リポジトリの作業ツリーを汚さない**場所（セッションのスクラッチ領域か `/tmp`）に置く。作業ツリー直下に置くと未追跡ファイルが残り、環境によっては後片付けの `rm` が許可で弾かれて消し残る。この置き場所の判断はハーネスの案内に従えばよいので、各 SKILL.md には書かない。

# テンプレートは検出 → フォールバック

`gh-pr-create` / `create-issue` はリポジトリの PR/Issue テンプレートを所定パスで探し、あればそれを埋め、なければ自前のフォールバックテンプレートを使う。プレースホルダ（空欄・`<!-- -->`）は残さず実内容に置換する。

# Citations

[1] `skills/gh-pr-create/SKILL.md`, `skills/create-issue/SKILL.md`, `skills/gh-review/SKILL.md`, `skills/gh-release/SKILL.md`, `skills/gh-init/SKILL.md`, `skills/git-init/SKILL.md` の本文。

[^kh-gh-init-mcp-origin]: `skills/gh-init/SKILL.md#作成に失敗したら名前を変えずに尋ねる` expect "clone_url" verified fe246712ee1f a1e25a8b.6df86f
