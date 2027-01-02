---
type: Convention
title: 外向き操作の安全則
description: 取り消しづらい外向き操作はユーザーの了承を得てから行い、push はまず試して失敗時にユーザーへ委譲し、既定は保守的に倒す本リポジトリ共通の安全規約。
tags: [safety, github, git, confirmation]
timestamp: 2027-01-01T00:00:00Z
---

外部に作用する操作（PR・Issue・レビュー・マージ・リリース・タグ）を扱うスキルに共通する安全側の取り決め。「うっかり外に出す」事故を防ぐための法則。

# 了承を得てから行う

外向きで取り消しづらい操作（関係者に通知される・公開される）は、**ユーザーの了承を得てから行う**。了承の取り方は 2 通りある。

- **作用の直前に内容を示して取る**：`gh-pr-create`、`create-issue`、`gh-release`、`gh-init` がこの形をとる。[^kh-consent-before-action]修正の指示があれば、反映して再提示する。
- **起動時の依頼を了承とみなす**：人間が後で結果を確かめる箇所があるときに限る。`gh-review` が置くのは submit されない下書きで、submit はユーザーが行う。[^kh-consent-at-start]loop-dev プラグインでは、PR のマージと Issue を ready にする判断を人間が行う。`loose-spec-dev` は、記録や成果物をレビューに出すための push と PR の作成を、起動時の依頼を了承とみなして行う。[^kh-consent-loose-spec]取り込まれる前にレビューで人が確かめるうえ、ゆるい仕様ごとに尋ねると、ユーザーの注意を不変条件と受け入れに集めるという目的に反する。利用者（rinse）が 2027-01-01 に決めた。

# push はまず試し、失敗したら委譲する

push と、push を誘発する操作は、**まず一度試す**（`git push origin <branch>`）。成功すればそのまま進む。失敗した場合（認証・パスフレーズ入力が対話的に必要、権限が無い等）は、無理に繰り返さず、その時点で**ユーザーに push を依頼する**。`gh-init` / `gh-pr-create` / `gh-release` に共通。

依頼するときは、失敗の内容を簡潔に伝え、実行してほしいコマンド（`git push origin <branch>`）を示す。ユーザー自身のシェルなら、エージェントの実行環境では入れられない対話的入力（SSH 鍵のパスフレーズ等）もできる。

なお「必ず委譲する」「`-u` を付けない／upstream を明示する」といった運用は利用者ごとの好みであり、本スキル群には埋め込まない（利用者固有の preference は各自の Memory 等で管理する）。

# 既定は保守的に倒す

ユーザーが明示しない限り、強い副作用のあるオプションは付けない。スキルが先回りで決めない。

- `gh-review`: レビューに `event` を付けない。付けると submit になる。PR をブロックするかを含め、どの event で出すかはユーザーが決める。[^kh-review-no-event]
- `gh-pr-create`: `--draft` は明示時のみ。既存 PR の更新では draft／ready の状態を変えず、本文のうち差分から導けない記述（Issue 参照、画像、チェック状態、人が書いた節）は残す。
- `gh-pr-create` / `create-issue`: 担当者・マイルストーンは希望時のみ。ラベルは内容（差分／課題）に合うものを既存ラベルから**自動選定**するが、付けすぎず、**存在しないラベルは作らない**（AI 作成を示すラベルのような運用ラベルも、適合すればこの選定で付く）。`gh-pr-create` が既存 PR を更新するときに外してよいのは変更の種類を表すラベルだけで、優先度・do-not-merge・レビューの状態などの運用ラベルは外さない。
- `gh-review` は確信の持てない指摘も捨てず、確度を示す。確度のタグを付けるのはユーザーに見せる一覧だけで、GitHub に置くコメントでは文面で表す。[^kh-review-confidence]

# git の規律

- **コミットに含めるのは今回の作業の変更だけ**。出所の分からない変更や秘密を含みそうなファイルは含めず、報告で挙げる。複数の関心事にまたがる変更は論理単位で分ける。
- **`git add -A` は禁止**。対象ファイルを明示列挙する（`git add -u` は追跡中の変更がすべて今回の作業の分のときだけ可）。
- **コミットメッセージは単一行**。prefix・scope・言語は `git log --no-merges` の慣習に合わせ、慣習が無ければ conventional-commit 風 prefix（`feat:` / `fix:` / `refactor:` ...）の英語にする。ユーザーやハーネスが求める trailer は空行を挟んで付けてよい。
- **default ブランチ上では `git log` で運用を見る**。直接積む運用ならそのままコミットし、マージ・PR 経由の運用ならブランチを切ってから。判断材料が無ければそのままコミットする。

いずれも `git-commit` が受け持ち、コミットを伴う他のスキル（`concurrent-dev` の Subagent を含む）はやり方を書かずに `git-commit` を参照する。

これらは [スキル設計の思想](/this-repo/skill-design-philosophy.md) の「合成主義」「アクションスキルの共通骨格」の確認・後処理ステップに対応する。

# Citations

[1] `skills/gh-pr-create/SKILL.md`, `skills/create-issue/SKILL.md`, `skills/gh-review/SKILL.md`, `skills/gh-release/SKILL.md`, `skills/gh-init/SKILL.md`, `skills/git-commit/SKILL.md` の本文。

[^kh-consent-before-action]: `skills/gh-pr-create/SKILL.md#内容を示して了承を得てから作用する` `skills/create-issue/SKILL.md#内容と起票先を示して了承を得る` `skills/gh-release/SKILL.md#内容を示して了承を得てから作る` `skills/gh-init/SKILL.md#作成と push の内容を示して了承を取る` verified fe246712ee1f c4846f25.30fcee
[^kh-consent-at-start]: `skills/gh-review/SKILL.md#pending review として置き submit は任せる` verified fe246712ee1f e8c103db.985e1e
[^kh-review-no-event]: `skills/gh-review/SKILL.md#指摘はユーザーの判断として下書きする` verified fe246712ee1f f190ec35.9c0e5e
[^kh-review-confidence]: `skills/gh-review/SKILL.md#深刻度と確度はチャットの一覧にだけ付ける` verified fe246712ee1f 1e95ae60.c09c0c
[^kh-consent-loose-spec]: `skills/loose-spec-dev/SKILL.md#記録はゆるい仕様ごとに成果物と別に残す` expect "起動した依頼を了承とみなし" external verified 46403ac25ff4 89bd2397.7c1dee
