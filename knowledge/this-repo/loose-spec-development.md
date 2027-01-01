---
type: Design Principle
title: ゆるい仕様駆動開発の決定と出どころ
description: loose-spec-dev が運用する開発手法について利用者が決めたこと（項目を書き換えない、撤回で成果物を捨てる理由と範囲、大きなプロジェクトと開発者のユーザーを前提に入れる、手法の定義を独立した文書に置き本文を運用書として組み立てる、作業場所の作り方を書かない）と、その出どころ。
tags: [loose-spec-dev, design-principle, orchestration]
timestamp: 2027-01-01T00:00:00Z
---

`loose-spec-dev` の本文と reference には、手法の規則だけが書かれている。
規則の理由は、利用者（rinse）が 2026-12-30 に、スキル作成の依頼、PR #24 のレビュー、手法を大きなプロジェクトでも使える形にする依頼の三つで述べ、2027-01-01 に、同じ PR のレビューで足した。
理由を知らずに本文を直すと、利用者が退けた形に戻しかねないので、理由と出どころをここに残す。
以下の決定を変えるかどうかは、利用者に尋ねる。

# 手法は仕様変更の無い仕様駆動開発である

項目（動かさない部分を一つ書いたもの）は書き換えず、項目に対して行う操作は策定と撤回だけにする。[^kh-loose-spec-no-edit]
利用者は、この手法の根本にある理想を「仕様変更の存在しない仕様駆動開発」と述べた。
項目は矛盾なく積み重なり、項目に無い振る舞いの変更は仕様の外に置かれ、効いている項目の集まりがプロジェクトの像になる。

この理想から、依頼の中身は、項目か、動かせる部分への注文かの二つに分かれる。
頼まれたが項目にしなかったことを記録する場所は設けない。設けると、項目でも注文でもない三つ目の区分ができる。
記録にある「場所」と「作業中」は、単位の成果物がどこにあるかを示すだけで、依頼の中身を書くものではない。

# 成果物を捨てるのは項目を最小限にする動機のためである

項目が撤回されたら、使えそうなコードがあっても、その項目が効いていた成果物を捨てる。[^kh-loose-spec-discard]
捨てる負担があることで、利用者とエージェントの両方が、項目を最小限にしようとする。これが利用者の述べた理由である。

本文に書く理由も、この動機にする。
「前の前提で書いたコードに手を入れると、覆った前提が構造に残る」のようにコードの質を理由にすると、覆った前提と関係の無いコードは残してよいと読める。
同じ理由で、条件を緩めるだけの撤回でも捨てる。前の成果物が新しい仕様と矛盾しないことを残す理由にすると、緩める撤回では何も捨てなくなる。

# 捨てる範囲は項目が効く範囲と同じにする

項目は、置いた単位と、その中のすべての単位に効く。撤回で捨てるのも、項目を置いた単位の成果物で、中の単位の分を含む。[^kh-loose-spec-scope]
効く範囲と捨てる範囲がずれると、撤回された項目のもとで作られた成果物が、捨てられずに残る。
範囲を同じにすると、捨てる負担は、項目の数だけでなく、項目を外側の単位に置くことにもかかる。

利用者は PR #24 のレビューで、単位どうしの依存を次の二つに分けて扱うと決めた。

- **項目が前提にしている依存**：ほかの項目が、撤回する項目が成り立たないと成り立たない。両方を撤回する。
- **実装が使っているだけの依存**：ほかの単位が、撤回する単位の振る舞いに頼っているが、その単位の項目は成り立ちうる。頼っている単位は捨てない。

追加したい項目が効いている項目と矛盾するときは、効いている項目のほうを撤回する。これも利用者の判断である。

実装が使っているだけの依存は、単位間の項目で扱う。
単位がほかの単位に頼ってよいのは項目に書かれた振る舞いだけで、頼っていた項目が撤回されたら、頼っていた単位を、代わりの項目に頼る形か、要る処理を自分の場所に持つ形に直す。[^kh-loose-spec-dependents]
この扱いは、次の節の依頼に応えた設計である。
撤回する単位の成果物から、ほかの単位に要る部分を見分けて残すやり方は、単位の境界がコードに無いと、撤回のたびに実装を読み解くことになり、単位が増えると続かない。

頼っていた単位を直すワーカーは、捨てた成果物を読み、要る処理を自分の場所へ写してよい。[^kh-loose-spec-dependents-copy]
利用者が 2027-01-01 に決めた。その単位の項目は撤回されていないので、書き直す負担を課す理由が無い。

# 大きなプロジェクトと開発者のユーザーを前提に入れる

利用者は 2026-12-30 に、手法を大きなプロジェクトでも使える形に発展させることと、ユーザーに開発者としての背景を求めないと読める前提をなくすことを求め、枠組みを根本から見直すことも認めた。
本文の次の組み立ては、この依頼に応えた設計である。

- **単位は入れ子になり、リポジトリの中に場所を持つ。** 項目を最も内側の単位に置くことで、撤回で捨てる範囲を、一人のワーカーが作り直せる大きさに収める。[^kh-loose-spec-innermost]
- **記録の変更と成果物の受け入れは、リポジトリの運用に通す。** 複数の人が使うリポジトリでは、受け入れ済みの版へ直接コミットできず、黙って先へ進んだことを受け入れとは扱えない。[^kh-loose-spec-acceptance]レビューに出すための push と PR の作成で了承をどこで取るかは、[外向き操作の安全則](/this-repo/external-action-safety.md) が扱う。
- **ユーザーの背景を決めない。** ユーザーに求めないのは、効いている項目を覚えていることだけである。手法の言葉での指示も、記録の直接の編集も、項目への操作として受ける。[^kh-loose-spec-user]

利用者が述べたのは依頼であり、個々の決まりではない。

# 手法の定義は独立した文書に置き、本文は運用書として組み立てる

手法の定義は、reference に「ゆるい仕様駆動開発」という文書として置き、SKILL.md はそれを定義として参照する。[^kh-loose-spec-definition-doc]
利用者が 2027-01-01 に決めた。手法の名前を「ゆるい仕様駆動開発」とすることも、同じときに決めた。

SKILL.md は、単位一つを最初から最後まで通す手順ではなく、出来事ごとの応じ方を軸に、運用だけを書く。[^kh-loose-spec-operations]
利用者は 2026-12-30 のレビューで、このスキルを単純な手順書ではなく開発手法の運用書と位置づけた。
オーケストレーターが手法の運用者である。

手順を軸に組み立てると、項目の積み重ね、過去の項目の撤回、記録の残し方が、手順の後ろに足された扱いになる。利用者はこれを設計の不足と評価した。

# 作業場所の作り方は本文に書かない

worktree の作り方や片付け方のような、作業場所の手段は本文に書かない。[^kh-loose-spec-no-worktree]
利用者はレビューで、それはこのスキルの範疇ではないと判断した。
手法が求めるのは、受け入れ前の成果物を、受け入れ済みの成果物から切り離して捨てられることだけである。

# Citations

[1] `skills/loose-spec-dev/SKILL.md` と `skills/loose-spec-dev/references/` の本文。
[2] 利用者の発言: 2026-12-30 のスキル作成の依頼、PR #24（https://github.com/rinse/skills/pull/24）のレビューの会話、同じ日の大きなプロジェクトへの対応の依頼、2027-01-01 の同じ PR のレビューの会話。確かめ直すときは利用者に尋ねる。

[^kh-loose-spec-no-edit]: `skills/loose-spec-dev/references/loose-spec-driven-development.md#項目への操作は策定と撤回の二つだけである` expect "一度策定した項目は書き換えない" external verified b6cba9a59ca7 ef3e9efd.c62b5c
[^kh-loose-spec-discard]: `skills/loose-spec-dev/references/rebuild.md#撤回の手順` expect "使えそうな部分があっても使わせない" external verified b6cba9a59ca7 30b550c1.c893d3
[^kh-loose-spec-scope]: `skills/loose-spec-dev/references/loose-spec-driven-development.md#項目が効く範囲と捨てる範囲は同じである` expect "中の単位の分も含めて捨てる" external verified b6cba9a59ca7 54ac5d64.c295e8
[^kh-loose-spec-dependents]: `skills/loose-spec-dev/references/rebuild.md#撤回の手順` expect "その単位の場所に持たせる" external verified b6cba9a59ca7 30b550c1.08f820
[^kh-loose-spec-innermost]: `skills/loose-spec-dev/SKILL.md#項目は最も内側の単位に置く` expect "一度の作業で作り直せる大きさ" external verified b6cba9a59ca7 73a103c5.716990
[^kh-loose-spec-acceptance]: `skills/loose-spec-dev/SKILL.md#受け入れは取り込みの条件で決める` expect "取り込みに求める条件" external verified b6cba9a59ca7 62874b92.1add09
[^kh-loose-spec-user]: `skills/loose-spec-dev/SKILL.md#オーケストレーターが手法を運用する` expect "効いている項目を覚えていなくてよい" external verified b6cba9a59ca7 fcd4cded.9be690
[^kh-loose-spec-operations]: `skills/loose-spec-dev/SKILL.md#オーケストレーターが手法を運用する` external verified b6cba9a59ca7 fcd4cded.c142ea
[^kh-loose-spec-no-worktree]: `skills/loose-spec-dev/SKILL.md#受け入れ前の成果物は作業場所で作らせる` reject "worktree" external verified b6cba9a59ca7 c0ff15ef.99c415
[^kh-loose-spec-dependents-copy]: `skills/loose-spec-dev/references/rebuild.md#撤回の手順` expect "写させてよい" external verified b6cba9a59ca7 30b550c1.1485a8
[^kh-loose-spec-definition-doc]: `skills/loose-spec-dev/SKILL.md#手法の定義は最初に読む` expect "references/loose-spec-driven-development.md" external verified b6cba9a59ca7 955b075e.15fd76
