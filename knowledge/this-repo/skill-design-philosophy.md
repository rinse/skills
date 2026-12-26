---
type: Design Principle
title: スキル設計の思想
description: スキル固有の判断と機械作業を分離し、合成主義で出力を組み立てる本リポジトリ共通の設計思想と、アクションスキルの共通骨格。
tags: [skill-authoring, design-principle, philosophy]
timestamp: 2026-12-26T15:10:00Z
---

個々のスキルの手順の裏にある、繰り返し現れる設計上の判断。これを掴むと「なぜこのスキルはこう書かれているか」が読める。

# スキル固有の判断を冒頭で宣言する

スキルは、紹介の一行の直後に `## スキル固有の判断` の章を置き、何を判断するかだけを「このスキル固有の判断は〜」の一文で書く。
判断の手順、基準、根拠はこの章に書かず、別の章（「〜の決め方」など）に分ける。[^kh-judgment-section-only-what]
この分け方は利用者（rinse）の 2026-12-26 の依頼で決まった。変えるかどうかは利用者に尋ねる。
**スキル固有の判断**とは、機械的なコマンドでは埋められず、そのスキルが無ければエージェントが誤るか、ユーザーの期待と違う振る舞いをする判断を指す。

- `gh-release`: 次のリリースの bump 種別と、リリースノートに何を載せるかを決める。[^kh-judgment-gh-release]
- `gh-pr-create`: PR のタイトルと本文に何を書くかと、更新時に既存のタイトルと本文のどこを書き換えどこを残すかを決める。[^kh-judgment-gh-pr-create]
- `concurrent-dev`: 依頼をタスクに分けて同時に走らせる波を決め、並列に作られた変更同士の食い違いとその揃え方を決める。[^kh-judgment-concurrent-dev]
- `knowledge-maintenance`: コードの周りの暗黙の知識と関係ごとに、knowledge として明示するかコードに任せるかを決める。[^kh-judgment-knowledge-maintenance]

何をスキルにするかの基準もこの判断から決まる（[何をスキルにするか](/this-repo/what-to-make-a-skill.md)）。

書き手への含意: スキルは「手順の列挙」で終わらせず、**どこに思考を集中すべきか**を読み手（実行する Agent）に教える。

# 合成主義 ── パススルーしない

入力をそのまま流用せず、**全体を読んで出力を組み立て直す**のが一貫した態度。

- `gh-pr-create` は `gh pr create --fill` を使わない。中間コミットの雑なメッセージを流用せず、差分全体からタイトル・本文を合成する。既存 PR の更新でも古い本文に追記せず合成し直し、差分から導けない記述だけを残す。
- `gh-release` のノートも最終的な変更だけを反映し、過程は捨てる。
- コミットメッセージは単一行 + conventional-commit 風 prefix で統一（[git 規律](/this-repo/external-action-safety.md) 参照）。

# アクションスキルの共通骨格

外部に作用するスキル（gh-、release など）はほぼ同じ流れを踏む。新規スキルもこの骨格に乗せると一貫する。

1. **ガードと前提確認** — 依存ツールの有無・対象が適用範囲か（[ツール検出とフォールバック](/this-repo/tool-gating-and-fallbacks.md)）
2. **コンテキストの収集** — 差分・ログ・テンプレートを読む
3. **合成** — タイトル・本文・バージョン等を組み立てる
4. **確認** — 実行前にユーザーへ提示して了承を取る（[外向き操作の安全則](/this-repo/external-action-safety.md)）
5. **実行**
6. **後処理** — 一時ファイルの片付け・結果（URL 等）の報告

骨格は共有するが、各 SKILL.md に手順書として書き写さない。依存ツールの導入・push 失敗時の委譲・GitHub MCP での代替のような定型は一行で済ませ、本文はそのスキル固有の判断（核）に使う。モデルはツールの不在や認証失敗を自力で扱えるので、手順を細かく書くほど発火時に読むトークンが増えるだけになる。

# スキルは合成される単位

スキルどうしが処理を引き渡し合う。一枚岩の巨大スキルを避け、小さなスキルの連携で大きな仕事をこなす。

- `git-init` はリモート作成を `gh-init` に委譲する。
- `concurrent-dev` はコミットを `git-commit` の規約に従わせ、PR 化は `gh-pr-create` に渡す（「push・PR 作成はしない」と明示）。

この姿勢は Agent Skills 公式の「compose capabilities」「structure for scale」と整合する（[ベストプラクティス](/agent-skills/authoring-best-practices.md)）。

# Citations

[1] `skills/gh-release/SKILL.md`, `skills/gh-pr-create/SKILL.md`, `skills/concurrent-dev/SKILL.md`, `skills/knowledge-maintenance/SKILL.md`, `skills/git-init/SKILL.md` の本文。
[2] 公式の設計原則: [スキル執筆のベストプラクティス](/agent-skills/authoring-best-practices.md)

[^kh-judgment-section-only-what]: `skills/skill-creator/SKILL.md#SKILL.md の書き方` expect "何を判断するかだけ" expect "別の章に分けて書く" external verified 81664485bd94 277521dd.e633ac
[^kh-judgment-gh-release]: `skills/gh-release/SKILL.md#スキル固有の判断` verified 81664485bd94 d7f71184.36bc4b
[^kh-judgment-gh-pr-create]: `skills/gh-pr-create/SKILL.md#スキル固有の判断` verified 81664485bd94 ee950f45.ce61bc
[^kh-judgment-concurrent-dev]: `skills/concurrent-dev/SKILL.md#スキル固有の判断` verified 81664485bd94 cd720313.503c40
[^kh-judgment-knowledge-maintenance]: `skills/knowledge-maintenance/SKILL.md#スキル固有の判断` verified 478a95a54ebd b4178284.50ee32
