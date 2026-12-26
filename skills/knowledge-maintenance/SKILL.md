---
name: knowledge-maintenance
description: Keep a repository's knowledge (knowledge/, docs/, AGENTS.md) true, making explicit only the constraints and relations its code leaves implicit. Use when recording insights, after changing code or when a user or review overturns a decision, or to audit or score knowledge (知見をまとめて, ナレッジを点検して, audit the docs). Not for agent memory.
license: MIT
metadata:
  author: rinse <rinse418@gmail.com>
  source: https://github.com/rinse/skills
---

# Knowledge Maintenance

リポジトリの knowledge（`knowledge/` と `docs/` の Markdown、AGENTS.md、CLAUDE.md）を正しい状態に書き直し続けるスキル。

## スキル固有の判断

このスキル固有の判断は、作業で触れたコードの周りにある暗黙の知識と関係のそれぞれについて、knowledge として明示すべきか、明示せずコードに任せるべきかを決めることである。
任せられるものまで書くと、コードだけが変わったときに食い違う写しになる。任せられないものを書かないと、知らずにコードを変えた人を止めるものが無い。

候補は、リポジトリだけを読んで立てた予測が外れた箇所から挙げる。実行したら失敗した、別のファイルも直さないと動かなかった、提案を利用者が覆した、レビューで不備を指摘された、といった箇所である。
候補ごとに、リポジトリと既存の knowledge を検索してから、次の問いを上から順に当てる。

| 問い | Yes のときの判断 |
|---|---|
| コードが既に示しているか。破るとコンパイル、型検査、リンタ、テストのどれかが失敗するか、その箇所のコードやコメントを読めば分かる | 書かない |
| コードで示せるか。型、共有の定数、生成、テスト、リンタの規則で表せる | 依頼の範囲ならコードを直す。超えるなら提案し、コードで示されるまでは knowledge に書く |
| 複数の箇所のコードを組み合わせれば導けるか | 書かない。導出が重く入力の変化がまれなときと、実際に間違えて導出したときだけ、[references/derived.md](references/derived.md) を読んで残すかを決める |
| どれにも当たらない | knowledge として明示する |

- 結果がコードに表れていても、理由を知らない人が覆される前の案に戻しかねないなら、理由と出どころを書く。
- その場限りの指示や事情と、どのリポジトリにも効く利用者個人の好みは書かない。
- 候補が無ければ、何も書かない。

## Knowledge の定義

knowledge とは、コンパイル時にチェックされるコード上のグラフ構造に対して、コードが暗黙のものとしているノードとエッジを補い、コードの明示的なグラフ構造を強化するものである。
ノードは関数、型、変数、設定のキー、ファイル、文書の節などで、エッジは呼び出し、import、型の参照のようにツールでたどれる関係である。

- **暗黙のエッジ**：コード上のノードとノードの間の暗黙の関係（ノード <暗黙の関係> ノード）。例：サーバーとブラウザのキャッシュの有効期限は、同じ値でなければならない。
- **暗黙のノード**：言語の表現力の問題でコードにできなかったノード（ノード <-> <暗黙のノード>）。例：在庫数を変える処理は、ロックを取ってから呼ばなければならない。
- **外部知識**：暗黙のノードのうち、リポジトリの外に根拠があるもの（<外部知識> -> ノード）。利用者や顧客の要望、決定の理由、レビューの指摘、外部の仕様など。コードと関係なく変わり、変わるとコードの見直しが要る。例：取引先が Excel で開くので、書き出す CSV には BOM が要る。

## ノードの示し方（アンカー、出どころ）

- つながるコード上のノードは、主張の文末の脚注に**アンカー**（`path::名前` か `path#見出し`）で示す。
- コードの外に根拠があるものは、同じ段落に**出どころ**（誰の要望や決定か、どの仕様か、何を実行して分かったか）と、確かめ直す方法（コマンド、URL、尋ねる相手）を書く。
- 暗黙のエッジは、つながる各ノードのコードにも、相手と守る関係を述べたコメントを同じ脚注の参照とともに書く。

書式と例は、knowledge を書く前に [references/writing.md](references/writing.md) で確かめる。

## 書くことは今の状態への置き換えである

新しく書くときも、コードの変更に合わせて直すときも、点検で直すときも、同じ手順を使う。

1. **関係する記述を集める。** 対象のノードの名前で knowledge を検索する。
2. **変更後の状態から書き直す。** 段落か節を単位に、今成り立つ事実だけで組み立て直し、既存の文の後ろに足さない。足すと、もう無い A を否定する「A ではなく B」のような文が残る。A を退ける理由を書くのは、A が今も選べる選択肢のときだけにする。
3. **偽になった記述を、別のファイルにあるものも含めて同じ変更の中で消す。**
4. **照合する。** アンカーの中身を読んで主張が成り立つと確かめてから `stamp` し、`scan` で VALID になったことを見る。

脚注は、今回書き直した節の主張にだけ付ける。

## Knowledge を書くきっかけ

AGENTS.md（無ければ CLAUDE.md）に、このスキルを使うきっかけの 1 行が無ければ、[references/writing.md](references/writing.md) の文を足して報告する。

### コードを変えたとき

コミットの前に、変更が触れた knowledge を探す。既にコミットしたなら、`HEAD` の代わりにベースブランチとの merge-base を渡す。

```
python3 <このスキルのディレクトリ>/scripts/knowledge-health.py scan --since HEAD
```

- 出てきた記述を読み、偽になったものを書き直し、今も正しい主張は `stamp` し直す。偽になった記述が値や一覧の写しなら、新しい値に直さずに消す。
- 何も出なければ、変えたノードの名前で一度検索し、それでも無ければ終える。変更の内容は knowledge に書き写さない。
- `external` か `derived` の付いた主張が出たら、[references/external.md](references/external.md) か [references/derived.md](references/derived.md) に従う。
- スクリプトが Traceback や git のエラーで止まったら、出力をそのまま利用者に伝える。使い方は `-h` で読み、ソースは読まない。

### 外部知識が変わったとき

利用者や顧客が考えを変えた、レビューで指摘を受けた、外部の仕様が変わったときは、[references/external.md](references/external.md) を読み、knowledge を書き直してから、影響を受けるコードを見直す。

## Knowledge を確認なしで消してよい範囲

確認なしで消してよいのは、偽であることを確かめた記述だけである。コードについての記述は、コードを読むか実行して確かめる。外部知識は、出どころの人が覆したか、出どころの仕様が変わったことで確かめる。
次の記述は消さずに、箇所と理由を示して利用者に判断を求める。

- 真偽を確かめていない記述と、正しいが価値が低いだけの記述
- 外部知識や守るべき規範を述べていて、コードと食い違う記述。誤っているのはコードかもしれない。
- 前提（脚注の `premise`）が崩れた決定

## 点検と採点は evaluation を読んで行う

点検、採点、PR で古くなるものの確認、網羅度や使用実績の測定、暗黙のエッジの探索を頼まれたら、始める前に [references/evaluation.md](references/evaluation.md) を読む。

## 報告して終える

候補ごとの判断とその理由（コードに任せたものも含む）、書き直した箇所、確認せずに消した記述、変えたコード、利用者の判断を待つ記述と提案を挙げる。
コミットは、依頼に含まれているときだけ行う。

## Reference

### Knowledge の書き方と体裁

- [references/writing.md](references/writing.md)：concept の切り方、主張とアンカーの書式、`stamp` の使い方。knowledge を書く前に読む
- [references/external.md](references/external.md)：外部知識の書き方と、変わったときのコードの見直し。外部知識を書くときも読む
- [references/derived.md](references/derived.md)：Derived knowledge（コードから導いた結果のキャッシュ）を残す判断と、入力の追跡

### Knowledge の評価

- [references/evaluation.md](references/evaluation.md)：点検と採点の手順。網羅度の測定と再生成の手順は、ここから辿る
