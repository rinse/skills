# AGENTS.md

## Knowledge

スキル群の横断的な法則と Agent Skills プラットフォームの仕様を [OKF](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md) の knowledge bundle にまとめてあります。入口は [knowledge/index.md](knowledge/index.md)。

- description や frontmatter を書くときは [スキル執筆の規約](knowledge/this-repo/skill-authoring-conventions.md)
- 新しいスキルの構成を決めるときは [スキル設計の思想](knowledge/this-repo/skill-design-philosophy.md)
- PR・Issue・タグなど外向きの操作を扱うスキルを書くときは [外向き操作の安全則](knowledge/this-repo/external-action-safety.md)
- SKILL.md の仕様上の制限を確認するときは [Skill フォーマットと段階的開示](knowledge/agent-skills/skill-format-and-loading.md)

コードを変えたとき、または利用者の返答やレビューで自分の案や既存の決定が覆ったときは、コミットの前に knowledge-maintenance スキルで、関係する knowledge を書き直す。

検証は `uv run scripts/validate_skills.py`。

## 既存のファイルを編集の際は、過去の版への言及をなくす

成果物は、自分の過去の版と、自分を生んだ会話を知らないようにします。

1. コード、コメント、文書には、最終版だけを読む読者にとって今真であることだけを書きます。
    - 何をどう変えたか、なぜ変えたかは、返信やコミットメッセージに書きます。
2. そのため変更が及ぶ段落、節、関数を単位に、変更後に成り立つ事実から書き直します。
    - 文を 1 つずつ差し替えると、文書のどこにも無い旧版を指す否定や、旧文のための前後の構造が残ります。
3. CHANGELOG、ADR、移行ガイドのように、履歴を書くことが目的の文書はこのルールの対象から除外します。
