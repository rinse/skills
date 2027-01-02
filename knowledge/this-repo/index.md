# このリポジトリのスキル設計の法則

`skills/` 配下の全 SKILL.md を読み通して見えてくる、スキル群に共通する規約と設計思想。個々のスキルの説明（[README](../../README.md) にある）ではなく、**全体に通底するパターン**を扱う。

* [何をスキルにするか](what-to-make-a-skill.md) - 既定の振る舞いと期待する振る舞いの差を毎回同じ基準で埋めるものだけをスキルにし、それ以外のニーズの置き場所を決める
* [スキルの検証の題材](skill-verification-material.md) - スキル無しで期待とずれる実際の依頼を題材にし、作成の会話、ユーザーの実例、許可を得た使う側のセッションの順に探す。作った後は実使用で確かめる
* [スキル執筆の規約](skill-authoring-conventions.md) - 言語（本文 JA / description EN）・命名・frontmatter・ファイル構成
* [スキル設計の思想](skill-design-philosophy.md) - スキル固有の判断の宣言、合成主義、アクションスキルの共通骨格、スキル間の合成
* [外向き操作の安全則](external-action-safety.md) - 取り消しづらい操作は了承を得てから、push はまず試し失敗時に委譲、保守的な既定、git 規律
* [ツール検出とフォールバック](tool-gating-and-fallbacks.md) - 依存ツールの検出・導入提案・「未導入 ≠ 対象外」・GitHub MCP フォールバック・body-file 技法
* [Subagent 委譲と worktree の制約](subagent-and-worktree.md) - 高コスト/並列作業を安価なモデルへ委譲し、判断はオーケストレーターが保持
* [ゆるい仕様駆動開発の決定と出どころ](loose-spec-development.md) - loose-spec-dev が運用する手法について利用者が決めたこと（不変条件を書き換えない、撤回で成果物を捨てる理由と範囲、大きなプロジェクトと開発者のユーザーを前提に入れる、定義の文書と運用書の分担、作業場所の作り方を書かない）と出どころ
