---
okf_version: "0.1"
---

# このリポジトリの knowledge bundle

`rinse/skills`（再利用可能な Agent 向け Skill のリポジトリ）について、**一度全体を読まないと見えてこない横断的な法則**と、**Agent Skills プラットフォームの仕様・ベストプラクティス**をまとめた knowledge です。

# このリポジトリのスキル設計の法則

リポジトリ内の全 SKILL.md を読み通して抽出した、スキル群に共通する規約・設計思想。新しいスキルを書く／既存スキルを直すときの拠り所。

* [何をスキルにするか](this-repo/what-to-make-a-skill.md) - スキルにする価値の基準と、スクリプト、memory、その都度の指示などスキル以外の置き場所
* [スキルの検証の題材](this-repo/skill-verification-material.md) - 効果を測るにはスキル無しで期待とずれる依頼が要る。題材の探し方と、作った後の実使用での確認
* [スキル執筆の規約](this-repo/skill-authoring-conventions.md) - 言語・命名・frontmatter・ファイル構成の取り決め
* [スキル設計の思想](this-repo/skill-design-philosophy.md) - スキル固有の判断と機械作業の分離、合成主義、アクションスキルの共通骨格
* [外向き操作の安全則](this-repo/external-action-safety.md) - 取り消しづらい操作は了承を得てから、push はまず試し失敗時に委譲、保守的な既定
* [ツール検出とフォールバック](this-repo/tool-gating-and-fallbacks.md) - 依存ツールの検出・導入提案・「未導入 ≠ 対象外」・MCP フォールバック
* [Subagent 委譲と worktree の制約](this-repo/subagent-and-worktree.md) - 高コスト/並列作業の委譲とオーケストレーターによる判断の保持
* [ゆるい仕様駆動開発の決定と出どころ](this-repo/loose-spec-development.md) - loose-spec-dev の手法について利用者が決めたことと、その理由

# Agent Skills（プラットフォーム）の仕様とベストプラクティス

Anthropic 公式の Agent Skills の仕組み。一次資料（platform docs / engineering blog）に基づく。

* [Skill フォーマットと段階的開示](agent-skills/skill-format-and-loading.md) - SKILL.md の構造・frontmatter の制限値・3 層のロード
* [スキル執筆のベストプラクティス](agent-skills/authoring-best-practices.md) - eval 駆動・規則への理由の添付・スケール時の分割・code と reference の使い分け
* [ランタイムと配布](agent-skills/runtime-and-distribution.md) - Claude Code での配置・サーフェス間の非同期・実行環境の制約・セキュリティ
