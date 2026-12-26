# ナレッジの評価の先行研究と先行事例

この文書は、knowledge-maintenance の評価の設計の根拠になった先行研究と先行事例を、健全度、価値、網羅度、指標の評価、実務の事例の軸ごとに並べる。
各項目には、書誌、要点、要件への反映、段階を書く。
要件の番号は [requirements.md](requirements.md) のものである。
精読した 5 件（DOCER、stale_fix のラベルの作り方、Gloaguen et al.、Tang et al.、アンカーとメタデータの置き場所）は、設計に移した規則まで書く。

段階は次の 3 つで示す。

- **v1**：最初の版の要件や規則に使った。
- **後の段階**：ログや学習が要る、後の段階の要件に使う。
- **根拠のみ**：設計の判断を支えるが、特定の処理には移していない。

書誌のうち、題名、著者、URL を確認できていないものは「未記録」と書く。
数値は各文献の報告のとおりに写す。

---

## 1. スキル無しの点検との比較

スキルを渡さない Opus のエージェントに、このリポジトリの `knowledge/` について「点検して、定量的に評価して」と依頼した。
結果は、このスキルが何を足すべきかの根拠になる。

- 対象は 13 ファイル、547 行だった。
- エージェントは主張を 70 件手で抜き出して照合し、正しい 48、一部不正確 11、矛盾 6、検証不能 5 と判定した。正確さは 48/65 = 74%。
- 1 回の点検に 157k トークンと 11 分を使った。
- 矛盾 6 件のうち 2 件は tool-gating の knowledge の記述だった。このファイルの最終更新の後に出典の SKILL.md へ入ったコミットは 0 で、記述は書いた時点ですでに古かったことになる。ファイル単位の変更量では見つからない。

既定のエージェントは、1 回の点検としては強い。
古い記述を見つける能力そのものは、スキルの有無で差にならない。
差になりうるのは次の 4 点である。

1. 分母（主張の集合）がエージェントの抜き出し方で毎回変わり、数値が回をまたいで比べられない。
2. 検証の結果が残らず、次の点検でも 70 件を最初から照合し直す。
3. PR の時点で走らない。
4. どの記述を残すべきか（価値）の基準が場当たりである。

このリポジトリでは、ファイル単位の日付が古い主張を隠す例も見つかっている。
`knowledge/this-repo/external-action-safety.md` の gh-review についての記述は、gh-review の変更（2366752、2026-11-23）で古くなった。
このファイルはその後 538e481 と 2b7b5db で更新されているので、ファイル単位の最終更新日や最終検証日では新しく見える。

同じ `knowledge/` をスキルを渡したエージェントに点検させた結果は次のとおりである。いずれも 1 回ずつの試行で、リポジトリのコピーで行った。

| 条件 | トークン | 時間 | 結果 |
|---|---|---|---|
| スキル無し | 157k | 11 分 | 70 件を手で照合し、矛盾 6 件。照合の結果は残らない |
| スキルあり、初回 | 259k | 21 分 | 97 件を主張として脚注に固定し、すべて照合。古い主張を書き直し、一般論 3 節の削除を提案。ナレッジは 55KB から 71KB に増えた |
| スキルあり、2 回目（コードの 3 か所を変えた後） | 97k | 7 分 | 印の付いた 7 件だけを照合し、偽の 1 件を書き直し、check の語 1 件を直した。無関係な変更には印が付かなかった |

初回はスキル無しより高くつくが、照合の結果が主張ごとに残るので、2 回目以降は変わったアンカーの主張だけを確かめれば済む。
スキル無しで見つかった 6 件の矛盾のうち、コードに依存する 4 件は初回の点検で書き直された。
残る 2 件（過去のスキル数の集計と、外部の API 仕様の beta ヘッダ）は、リポジトリのコードが変わっても真偽が変わらないので、このスキルは脚注を付けず、照合もしない。

**要件への反映**：脚注で主張の集合を固定し、毎回同じ項目の数値を出す（G1、FR-21）。検証の記録を脚注に残し、2 回目以降は変わった主張だけを確かめる（G2、NFR-5）。`--since` で PR の差分から点検する（G3、FR-19）。価値の判定に基準を置く（FR-10）。検証済みにするのは照合の後だけにする（§5.4、FR-6）。

---

## 2. 健全度

### 2.1 DOCER（精読）

- **書誌**：
  - Tan, Wagner, Treude. *Detecting outdated code element references in software repository documentation.* Empirical Software Engineering 29(1), 2024. https://link.springer.com/10.1007/s10664-023-10397-6
  - Tan, Wagner, Treude. *Wait, wasn't that code here before? Detecting Outdated Software Documentation.* ICSME 2023, pp. 553–557. https://arxiv.org/abs/2307.04291
  - 精読した版は arXiv 2212.01479v1 と 2307.04291v1、および実装（wesleytanws/DOCER、DOCER_tool）である。
- **要点**：
  - 抽出：`git grep -howIP` と 21 本の正規表現で文書から識別子を拾う。1 本目はバッククォートの中、残りは Treude 2014 の改訂版で、CamelCase、snake_case、ALLCAPS、`foo()`、`@x`、`$X` などを地の文から拾う。最左最長で重ならない。コードブロック専用の規則は無く、URL 用の規則は削除されている。`.DOCER_exclude` で除外できる。
  - スナップショット：文書を最後に変えた時刻以降の、最も古い first-parent のコミット（実質、文書を最後に変えたコミット）。比較の相手は HEAD。
  - 出現数：固定文字列、大小区別、ASCII の単語境界で数える（`git grep -howFI`）。探索対象は追跡ファイル全部からルートの README とバイナリを除いたもので、コメント、他の Markdown、HTML も数える。語がパスの全接尾辞か `/` 付きの形に完全一致すれば 1 を足す。
  - 判定：スナップショットで 1 以上、HEAD で 0。両方 0 のものは捨てる。
  - 評価：上位 1000 のプロジェクトのうち古い参照を含むものは 28.9%、参照の 3.9% が古く、平均 4.7 年放置されていた。解消の内訳はコード側 47.6%、文書の更新 39.1%、文書の削除 13.3%。報告した Issue 19 件の反応は、修正 5、肯定 4、誤検出 4、無反応 7。適合率と再現率は測られていない。
  - 誤検出の源：スナップショットの時点の出現がコメントだけの語、CHANGELOG の非推奨の告知、削除されたフラグが利用者向けには有効なまま、識別子は消えたが機能は残る場合、一般語（API、PRIMARY）、URL、HTML 文書との一致。
  - 見逃し：要素が残ったまま記述だけが古くなる場合、画像、外部の文書。見出し、リンク先、空白を含むコマンドは扱わない。
  - ツール版：`pull_request` で走り、全履歴を取得し（`fetch-depth: 0`）、先頭 10 件を PR にコメントする。PR の中のコミットが README に触れるとスナップショットが進み、それ以前の削除を見逃す。
- **設計に移した規則**：
  - そのまま使う：「基準の版で 1 以上、対象の版で 0」という判定。大小区別と ASCII の単語境界（日本語の文字は境界として働く）。パスの接尾辞との照合。
  - 探索対象から、ルートの README だけでなく対象のナレッジのファイルをすべて除く。ナレッジどうしの言及で出現数が 0 にならないのを防ぐため。
  - 抽出は、フェンスの外の空白を含まないインラインコード（3 文字以上、`<` と `>` を含まない）と相対リンクの先に絞る。地の文向けの正規表現は雑音になる。
  - リンク先は存在を直接確かめる。ディレクトリも接尾辞の集合に入れる。文書側の行番号を出す。
  - `--since <rev>` があれば基準の版を `<rev>` にして、ツール版の見逃しを避ける。
- **要件への反映**：FR-4 を DOCER の定義で書き、限界（挙動の変化は検出できない、誤検出の源）を明記した。FR-19 の基準の版の固定。
- **段階**：v1。

### 2.2 stale_fix のラベルの作り方（精読）

健全度のモデル（FR-7）の正解ラベルを、コミットの履歴からどう作るかについての 4 件をまとめて読んだ。

- **書誌**：
  - Rosa et al. ICSE 2021. 題名と URL は未記録。
  - Herbold et al. *Problems with SZZ and features.* Empirical Software Engineering, 2022. 題名の全体と URL は未記録。
  - Fluri, Würsch, Gall. WCRE 2007、Software Quality Journal 2009. 題名と URL は未記録。本文は取得できていない。
  - Panthaplackel, Li, Gligoric, Mooney. *Deep Just-In-Time Inconsistency Detection Between Comments and Source Code.* AAAI 2021. https://arxiv.org/abs/2010.01625
- **要点**：
  - Rosa et al.：GH Archive から、修正を表す語、バグを表す語、コミットのハッシュを含むメッセージを係り受けの規則で絞り、2 人の判定で 1,930 件の oracle を作った（自動抽出の適合率は約 54%）。oracle 自体の誤り率は測られていない。SZZ の変種は、R-SZZ が適合率 0.66、再現率 0.57、B-SZZ が適合率 0.39、再現率 0.69。原因が修正の報告より前であるという日付の条件で、適合率が 1〜8 ポイント上がる。修正が原因の行に触れない場合などは、どの変種も失敗する。
  - Herbold et al.：BUG と付いた issue の中央値 42.3% はバグでない。SZZ の修正コミットの適合率は約 0.52 で、主因は issue の種別の付け間違いである。素の blame は原因を 12.1% 余分に出す。ノイズのあるラベルで学習し清浄なラベルで評価すると有意差は無いが、ノイズのあるラベルで評価すると有意に悪化する。推奨は、小さな標本を手で清浄化してテストに使うこと。修正までの中央値は約 11 日、最大 474 日で、データの末尾には打ち切りの兆候がある。ラベルの誤りは特徴量の不足より深刻である。
  - Fluri et al.：コメントの変更の 97%（続編では約 90%）は、関連するコードと同じリビジョンで起きる。この数字はファイル内のインラインコメントのものである。API の変更に対するコメントは、後で書き直される。
  - Panthaplackel et al.：同じコミットでメソッドとコメントが両方変わった組を正例、メソッドだけが変わった組を負例にする。ノイズは 17〜20% で、正例は 26〜28%、負例は 8〜12% と正例のほうが多い。清浄化で F1 が 79.6 から 87.1 に上がった。
- **設計に移した規則**：
  - 同じコミットでの同時更新は co_change とし、stale_fix にしない。古かった期間が無いからである。無効化の証拠としては使う。
  - stale_fix は、検証 V の後、ナレッジの編集 K までにアンカーの変更があり、K が主張の行に触れ、体裁だけでなくアンカー由来の語（識別子、パス、値）を変えたものとする。
  - 原因は (V, K] の区間を `git log --no-merges -M -L` で列挙し、古くなった時点を最早と最遅の区間で持つ。
  - ラベルは層に分ける。メッセージがアンカーの SHA や名前を明示するものを高精度の層とし、2 人で確かめる。他の層は無作為抽出で適合率を測ってから使う。清浄な集合は評価専用にする。
  - 単位は「主張 × 検証の区間」とし、修正が観測されない区間は右側打ち切りにする。Panthaplackel et al. のように負例にはしない。HEAD で打ち切るほか、主張と無関係な改稿や削除の時点でも打ち切る。打ち切った区間のうちドリフトの大きいものも抜き出して監査する。
  - 待機期間 W は、そのリポジトリで古くなってから直されるまでの遅れの Kaplan–Meier 推定の 90% 分位点とし、コミット数と日数の両方で持つ。時間窓は確信度の層分けにも使う。
  - 別ファイルの Markdown では、ファイル内のコメントより同時更新がずっと少ないと見込む。
- **要件への反映**：FR-7（右側打ち切り、層、W）、FR-22（stale_fix と co_change の定義）、ER-1（W 以内の未修正を負例に入れない）、ER-2（高精度の層を正解にする）、ER-6（ドリフトの大きい打ち切りの監査）。
- **段階**：後の段階。

### 2.3 Wen et al.

- **書誌**：Wen, Nagy, Bavota, Lanza. ICPC 2019. 題名と URL は未記録。
- **要点**：1,500 のシステムと 332 万のコミットで、どの種類のコード変更がコメントの更新を引き起こすかを調べた。
- **要件への反映**：FR-5 の後の段階。ドリフトを行数ではなく変更の種類で数え、β を種類ごとに持つ。
- **段階**：後の段階。

### 2.4 Ibrahim et al.、Radmanesh et al.

- **書誌**：Ibrahim et al. Journal of Systems and Software 2012. 題名と URL は未記録。Radmanesh et al. 題名は未記録。https://arxiv.org/abs/2409.10781
- **要点**：いつもの同時更新のパターンから外れた変更は、将来の問題と関係する。
- **要件への反映**：FR-5 の後の段階。「いつもは一緒に変わるナレッジが今回は変わらず、アンカーだけが変わった」ことを特徴量にする。
- **段階**：後の段階。

### 2.5 Zimmermann et al.（ROSE）

- **書誌**：Zimmermann et al. ICSE 2004. 題名と URL は未記録。
- **要点**：同時変更の相関規則。
- **要件への反映**：FR-1 の後の段階。アンカーの無い記述に、コードとの同時変更の相関から暗黙のアンカーを提案する。
- **段階**：後の段階。

### 2.6 Kamei et al.

- **書誌**：Kamei et al. IEEE TSE 2013. 題名と URL は未記録。
- **要点**：変更単位の欠陥予測（JIT の品質保証）。拡散、規模、目的、履歴、経験にわたる 14 の特徴量を使う。
- **要件への反映**：FR-5 の後の段階。ドリフトの特徴量に、変更の拡散と変更者を加える。
- **段階**：後の段階。

### 2.7 DocAgent、On-demand documentation、CodeWiki

- **書誌**：DocAgent. ACL 2025 Demo. 著者、題名、URL は未記録。Robillard et al.（On-demand documentation）. ICSME 2017. 題名と URL は未記録。CodeWiki. 著者と題名は未記録。https://arxiv.org/abs/2510.24428
- **要点**：DocAgent は文書の真実性を、参照する識別子の実在率（Existence Ratio）で安価に測る。Robillard et al. は、文書を保存せず必要なときに生成する考え方を示す。
- **要件への反映**：FR-4 の裏付け。v1 は実在率の比率ではなく、消えた参照を一覧で出す。`fact` を価値の基準で判定する（§5.5）ことの背景。
- **段階**：根拠のみ。

### 2.8 Truth Maintenance System

- **書誌**：Doyle, J. *A Truth Maintenance System.* MIT AI Lab Memo 521, 1979. https://dspace.mit.edu/entities/publication/5377b306-4ecc-4687-b1f5-78cbb4a0543a
- **要点**：信念ごとに根拠を記録し、根拠が崩れたら信念を更新する。信念は IN と OUT の二値である。
- **要件への反映**：FR-8。依存に沿って健全度の低下を伝播させる考え方の出どころである。連続値の伝播規則は TMS からは決まらないので、本スキルで定義する必要があると明記した。
- **段階**：後の段階。

### 2.9 PACMI

- **書誌**：*PACMI: Provenance-Aware Cascading Memory Invalidation for Long-Term LLM Agents.* 著者は未記録。https://arxiv.org/pdf/2610.05732
- **要点**：4 つの状態（active、needs-verification、historical-only、superseded）と型付きの依存の辺で、来歴に沿って連鎖的に無効化する。評価は人手の注釈と合成の 100 件で、連鎖のアブレーションに有意差は無い。
- **要件への反映**：なし。FR-8 で状態を複数に分けるときの参考にとどめる。根拠としては弱い。
- **段階**：後の段階。

### 2.10 STALE

- **書誌**：Chao et al. *STALE: Can LLM Agents Know When Their Memories Are No Longer Valid?* 2026. https://arxiv.org/abs/2605.06527
- **要点**：伝播による衝突の検出は、最良の手法でも 55.2%。対象は利用者の状態についてのメモリである。
- **要件への反映**：FR-8。伝播が未解決の課題であることの根拠。
- **段階**：後の段階。

### 2.11 TEPA

- **書誌**：著者と題名は未記録。https://arxiv.org/abs/2608.07429
- **要点**：世界の状態が反転する場面で、追記型で後勝ちのメモリは 0.210 と、メモリなしの 0.309 より悪い。有効性を明示的な状態として持ち、矛盾する証拠で前例を失効させる（監査用に残す）と 0.950 になる。合成データの小規模な実験である。
- **要件への反映**：FR-17。反証された主張は削除せず、失効の状態にして取得から外し、監査のために残す。
- **段階**：後の段階。

### 2.12 Vinayaka

- **書誌**：Vinayaka. *When Should LLM Agents Forget?* https://arxiv.org/abs/2611.17338
- **要点**：古いと判定した事実を落とすと、判定が完全なら成績が 0.19〜0.23 上がり、判定が粗いと 0.18 下がる。誤って落とす損失は、誤って残す損失より大きい。誤ったラベル付けも誤誘導になる。小規模な実験である。
- **要件への反映**：FR-17。EU が負の主張も既定では警告を付けて渡し、取得から外すのは `P(valid)` の較正を確かめた後だけにする。
- **段階**：後の段階。

### 2.13 ClashEval、Xie et al.

- **書誌**：*ClashEval.* NeurIPS 2024 Datasets and Benchmarks. 著者と題名の全体は未記録。https://arxiv.org/abs/2404.10198 。Xie et al. ICLR 2024. 題名は未記録。https://arxiv.org/abs/2305.13300
- **要点**：誤った取得文書が、正しい事前知識を 60% 超の割合で上書きする。事前知識とのずれが小さいほど、事前の確信が低いほど、取得文書が採用される。質問応答での大規模な評価である。
- **要件への反映**：§1.3、FR-17。リポジトリ固有の主張についてモデルは事前知識を持たないので、古くてもそのまま採用されやすい。もっともらしいまま偽になった主張ほど、誤誘導のコスト C を大きくする。
- **段階**：後の段階。

### 2.14 Lethbridge et al.

- **書誌**：Lethbridge, Singer, Forward. IEEE Software 2003. 題名と URL は未記録。
- **要点**：文書は一貫しては更新されないが、古い文書も多くの状況で役立ち続ける。
- **要件への反映**：§1.3、§5.5、FR-17。古いナレッジが無いより悪いかは種別による。C を種別で変え、設計判断の理由や概観は小さく、手順は大きくする。
- **段階**：後の段階。

### 2.15 Context Rot、Shi et al.

- **書誌**：Chroma. Context Rot. 2025. URL は未記録。Shi et al. ICML 2023. 題名と URL は未記録。
- **要点**：入力が長いほど性能が落ち、無関係な文（distractor）が 1 つあるだけでも下がる。
- **要件への反映**：FR-17 でコンテキストのコスト c を引くことの裏付け。古い主張は distractor として働く。
- **段階**：根拠のみ。

---

## 3. 価値

### 3.1 Gloaguen et al.（精読）

- **書誌**：Gloaguen, Mündler, Müller, Raychev, Vechev. *Evaluating AGENTS.md: Are Repository-Level Context Files Helpful for Coding Agents?* arXiv 2602.11988 v3（2026-09-29）. https://arxiv.org/abs/2602.11988
- **要点**：
  - 設計：SWE-bench Lite の 300 件（コンテキストファイルなし）と、CTXbench の 138 件（AGENTS.md か CLAUDE.md を持ち PR が 400 以上ある Python の 12 リポジトリ）。エージェントは Claude Code と Sonnet 4.5、Codex と GPT-5.2 および GPT-5.1 mini、Qwen Code。各 1 試行。条件はファイルなし、LLM 生成（`/init` など）、開発者のファイルの 3 つ。
  - 成功率：CTXbench はファイルなし 59.6%、LLM 生成 57.8%、開発者 62.0%。SWE-bench Lite はファイルなし 48.8%、LLM 生成 48.3%。ファイルなしと LLM 生成の差の p は 0.87 と 0.37、ファイルなしと開発者の差の p は 0.21、LLM 生成と開発者の差の p は 0.038。モデル別の差は雑音の範囲（標準誤差は約 4 ポイント）。
  - コスト：LLM 生成で SWE-bench Lite が 20%、CTXbench が 23% 増えた（p < 0.001）。開発者のファイルは平均 19%（Sonnet で 13%、GPT-5.2 で 42%）増えた。ステップ数は 2.5〜3.9 増えた。
  - 記述の種類：Sonnet が生成したファイルは、`/init` の戒めがあってもすべて概観を含む。変更対象のファイルに初めて触れるまでのステップは減らない。GPT-5.2 が生成したファイルからカテゴリを除くと、概観の除去では有意差が無く、テスト手順の除去ではコストが 21% と 16% 下がり（精度の差なし）、ツールと環境構築の除去では SWE-bench Lite のコストが 17% 下がった。長さは成功率ともコストとも相関しない。
  - 言及されたツールは、ほぼ言及されたときだけ使われる。uv は言及があると 1 件あたり 1.6 回、無いと 0.01 回未満だった。指示は行動を切り替えるスイッチとして働く。
  - 付録 B：ドキュメントを削除すると、LLM 生成が 1.7〜2.7 ポイント改善し、開発者のファイルを上回る。付録 B が示すのは「LLM 生成はドキュメントと重複する」までである。「開発者のファイルは重複しない情報を足す」という仮説の根拠は、LLM 生成との差の p = 0.038 だけである。
  - 推奨（原文）："Human-written context files should only include instructions required for coding agents that are not already present in the README (e.g., specific conventions or non-functional requirements), and be rigorously evaluated before adoption." および "repository overviews ... are not helpful"。
  - 限界：Python のみ。指標は解決率だけで、慣習の遵守は測っていない。
  - 版による違い：v1 から v2 で、抄録の結論が「下げる傾向」から「概して上げない」に、推奨の例が「特定のツール」から「特定の慣習や非機能要件」に変わった。引用は v3 による。
- **設計に移した規則**：FR-10 の基準を、測定の裏付けがあるか推奨だけかを区別して置いた。
  1. 概観とディレクトリの列挙は価値が低い（測定）。
  2. README と `docs/` と重複する記述は価値が低い（推奨と測定）。
  3. ツールとコマンドの言及は行動を変えるスイッチなので、必要なものだけを残す（測定）。
  4. 標準的なテスト手順は書かせず、非標準の手順だけを残す（測定）。
  5. 長さを価値の指標にしない（測定）。
  6. 非標準の慣習と非機能要件は価値が高い（推奨のみで未測定）。
  7. `/init` で生成した内容は、価値が低いものとして扱い始める（測定）。
  8. 効果を主張するには、有無の比較による評価を求める（推奨）。これは §1.3 の推定と評価の分離と ER-3 に当たる。
  - 判定の手がかり：コードから導けるかは、記述中のパスやコマンドがツリー、マニフェスト、Makefile、CI の定義に現れるかで見る。一般論かは、リポジトリ固有の要素（パス、識別子、設定キー、コマンド）を 1 つも含まないかで見る（推論による基準）。重複は、v1 のスクリプトでは行の完全一致で拾い（3.4 の Jiang & Nam）、節ごとの類似はエージェントが判断する。
- **要件への反映**：§1.2 の低品質の論証（生成した内容は既存のドキュメントと重複しやすい）と、成功率、コスト、有意性の数値。FR-10 の基準、FR-11 の結果変数をコスト側にする根拠、FR-17 のコンテキストのコスト c。
- **段階**：v1（FR-10）、後の段階（FR-11、FR-17）。

### 3.2 Lulla et al.

- **書誌**：Lulla et al. 題名は未記録。https://arxiv.org/abs/2601.20404
- **要点**：AGENTS.md があると、実行時間の中央値が 28.64%、出力トークンが 16.58% 減り、完了率は同程度だった。コストの向きは Gloaguen et al. と逆である。
- **要件への反映**：FR-11 で結果変数をコストの側（ツール呼び出し数、トークン数、実行時間）を主にする。Q3 のファイル全体を外す比較の設計。
- **段階**：後の段階。

### 3.3 Arabat & Sayagh

- **書誌**：Arabat, Sayagh. 題名は未記録。https://arxiv.org/abs/2606.13449
- **要点**：148 プロジェクトの 15,549 のエージェントの PR で、指示ファイルの導入の前後を比べると、マージ率が 20% 以上上がったプロジェクトは 27.7%、20% 以上下がったものは 26.35%だった。観察的な研究で、示すのは相関だけである。
- **要件への反映**：Q3 の観察的な比較の設計。
- **段階**：後の段階。

### 3.4 Jiang & Nam

- **書誌**：Jiang, Nam. MSR 2026. 題名は未記録。https://arxiv.org/abs/2512.18925
- **要点**：401 リポジトリの Cursor のルールを、Project、Convention、Guideline、LLM Directive、Example に分類した。全行の 28.70% は、他の文書やテンプレートからのコピーによる完全一致の重複だった。Convention と LLM Directive はアンカーを持たない。
- **要件への反映**：FR-10 の重複（README と他の文書との行の完全一致を、決定的な判定として v1 に入れた）。Q2（アンカーを持たない記述の種別）。
- **段階**：v1。

### 3.5 Agent READMEs

- **書誌**：Chatlatanagulchai et al. *Agent READMEs: An Empirical Study of Context Files for Agentic Coding.* 2025. https://arxiv.org/abs/2511.12884
- **要点**：コンテキストファイルには非機能要件がほとんど書かれていない。
- **要件への反映**：§1.2。Gloaguen et al. が価値が高いとする非機能要件が、実際には書かれていないことの裏付け。
- **段階**：根拠のみ。

### 3.6 コンテキストファイルの実態調査

- **書誌**：Mohsenimofidi et al. MSR 2026. 題名は未記録。https://arxiv.org/abs/2510.21413 。Chatlatanagulchai et al. PROFES 2025. 題名は未記録。https://arxiv.org/abs/2509.14744 。Galster et al. 題名は未記録。https://arxiv.org/abs/2602.14690
- **要点**：コンテキストファイルを持つリポジトリは 5%。AGENTS.md の 50% は一度も変更されない。169 のコミットのうち参照を更新したものは 2 つだった。どの数値がどの論文のものかは確認していない。
- **要件への反映**：FR-7、Q6。1 つのリポジトリでは stale_fix のラベルが足りない。
- **段階**：根拠のみ。

### 3.7 Verbalized Sampling

- **書誌**：Zhang et al. *Verbalized Sampling: How to Mitigate Mode Collapse and Unlock LLM Diversity.* ICML 2026. https://arxiv.org/abs/2510.01171
- **要点**：典型性バイアスが原因で、モード崩壊はその結果である。推論時にモード崩壊を緩和する方法を示す。
- **要件への反映**：§1.2。生成した内容が一般論に寄ることの説明に使い、ナレッジの生成への適用は外挿だと明記した。
- **段階**：根拠のみ。

### 3.8 ACE

- **書誌**：ICLR 2026. 著者と題名は未記録。https://arxiv.org/abs/2510.04618
- **要点**：brevity bias と context collapse を報告した。全文を書き直すと詳細が失われ、性能が急落する。項目単位の差分で更新すると 10.6% 改善した。
- **要件への反映**：§1.3、NFR-6。削減と修正は主張ごとの差分で行い、ファイル全体の要約や書き直しはしない。
- **段階**：v1。

### 3.9 Xiong et al.

- **書誌**：Xiong et al. 題名は未記録。https://arxiv.org/abs/2505.16067
- **要点**：experience-following についての研究。誤った記憶は複製され増幅され、メモリに書き戻されて伝播する。選別と削除で平均 10% 改善した。
- **要件への反映**：FR-16。書き込みゲートで、誤った主張を書く時点で止める。
- **段階**：後の段階。

### 3.10 V-usable information

- **書誌**：Ethayarajh, Choi, Swayamdipta. *Understanding Dataset Difficulty with V-Usable Information.* ICML 2022. https://proceedings.mlr.press/v162/ethayarajh22a.html
- **要点**：計算資源の制約を考えた情報量（V-usable information、PVI）を定義する。V-information は処理によって増えうる量であり、データ処理不等式に反することを論文が明記している。
- **要件への反映**：FR-10 の再構成困難度は、この情報量から着想を得た指標であり、その近似ではない。
- **段階**：後の段階。

### 3.11 ContextCite

- **書誌**：NeurIPS 2024. 著者と題名は未記録。https://arxiv.org/abs/2409.00729
- **要点**：文脈の一部をランダムに除き、疎な線形の代理モデルで各部分の寄与を推定する。コストは約 32 倍。事前知識で答えられる部分は、寄与が低く出る。
- **要件への反映**：FR-11。ε-ドロップアウトの結果を、除外のマスクに対する回帰で解析する。
- **段階**：後の段階。

### 3.12 Duan et al.、SelfCheckGPT

- **書誌**：Duan et al. COLM 2024. 題名と URL は未記録。SelfCheckGPT. 著者、会場、URL は未記録。
- **要点**：対数尤度による所属推定（membership inference）は、ほぼランダムだった（Duan et al.）。
- **要件への反映**：FR-10 のサプライザルを、対数尤度ではなく、サンプルの中で主張が再現される頻度で測る。
- **段階**：後の段階。

### 3.13 Aghajani et al.、Uddin & Robillard

- **書誌**：Aghajani et al. ICSE 2019、ICSE 2020. Uddin, Robillard. IEEE Software 2015. 題名と URL は未記録。
- **要点**：文書の問題を 162 種に分類した。曖昧さ、不完全さ、誤りが最も深刻である。
- **要件への反映**：FR-16。反証の条件が書けないほど曖昧な主張を差し戻す。v1 では、主張を「コードが変われば偽になりうる 1 文」に切る判断（§5.1）の裏付け。
- **段階**：後の段階。

---

## 4. 網羅度

### 4.1 Tang et al.、SWE-chat、OpenHands の StuckDetector（精読）

- **書誌**：
  - Tang et al. *How Coding Agents Fail Their Users.* arXiv 2605.29442 v2. 会場は未記録。https://arxiv.org/abs/2605.29442
  - SWE-chat. COLM 2026. 著者と題名は未記録。arXiv 2604.20779 v2. https://arxiv.org/abs/2604.20779
  - OpenHands. StuckDetector. URL は未記録。
- **要点**：
  - データ：SpecStory（`.specstory/history/` にコミットされた Markdown）の 14,789 と SWE-chat の 5,785 を合わせた 20,574 セッション。Claude Code が 6,648、Cursor が 3,234 など。セッションとコミットは紐づけていない（SWE-chat は Entire.io で 47.7% を一意に帰属させている）。
  - 押し返しの抽出：決定的な候補の絞り込みは無い。前処理で、サブエージェントの出力を親に寄せ、エージェントのターンを先頭と末尾を残して 5,000〜500 字に切り詰め、ユーザーのターンは全文を残す。次に GPT-5.4 がセッション全体から逐語の引用つきでエピソードを抽出し（適合率を優先し、確信の低いものは捨てる）、2 回目の LLM が引用だけで支持されるかを検証する。
  - 無効とした理由は 8 つあり、見えないエージェントの行動 35.7%、押し返しの無い意図の主張 19.6%、押し返しの無い無断の行動 15.0%、早期終了 13.0%、見えないプロジェクトの文脈 8.7% などである。検証で残ったのは 53.9%。
  - 抽出の適合率は 0.93（200 件）、再現率は順序尺度で 1.77/2（30 セッション）。
  - 症状は、制約違反 38.33%（そのうち 73.68% が指示の不遵守）、意図の誤読 27.0%、不正確な自己報告 22.6%、誤った実装 17.8%、プロジェクトの誤診断 11.6%、越権 10.2%。原因は、指示の不履行（C6）36.5%、判定不能（C7）26.9%、指示の不足（C1）15.4%、早まった行動（C3）11.1%。
  - 制約違反の出所は会話の中だけである。CLAUDE.md などのルールファイルに由来する違反は「見えないプロジェクトの文脈」として無効にされ、数えられていない。
  - 記述の欠如と不遵守を直接区別する情報は無い。代わりに、C1 と C3 は伝わっていない側、C6 などは伝えたのに守られない側として読める。
  - 誤りのあったセッションの次のセッションで誤りが起きる割合は 0.519 で、比較対象は 0.336 である。
  - SWE-chat：約 18,000 セッションで、69% が Claude Code。中断は `[Request interrupted by user]` の文字列で検出していると推測されるが、未確認である。押し返しは LLM による 4 値の分類（correction、rejection、failure_report、non_pushback）で、Qwen3.5-9B の精度は 4 値で 0.67、2 値で 0.79。correction は要求の変更を含むので率が高く、押し返しは全ターンの 50% に達する。
  - OpenHands の StuckDetector：最後のユーザーのメッセージ以降で、同じ行動と同じ観測が 4 回、同じ行動のエラーが 3 回、ユーザーの入力なしの連続が 3 回、2 つの行動の交互が 6 サイクル続いたら詰まりとする。
- **設計に移した規則**：
  - 候補は人間の反応を起点に決定的に抽出する（FR-13）。人間のプロンプトは、`type` が `user` で、`tool_result` だけではなく、`isMeta`、`isCompactSummary`、`isSidechain` が真でなく、本文が `<command-name>` などのタグで始まらないもの。中断は `[Request interrupted by user` の文字列、ツールの拒否は `The user doesn't want to proceed with this tool use` の文字列で拾い、理由を添える。`Permission to use` と `has been denied` を含む拒否は権限ルールによるもので、人間の訂正ではないので除く。
  - ループの閾値は OpenHands の値をとり、同じツールと同じ入力が 4 回、エラーが 3 回続いた箇所とする。
  - 直前のプロンプトの再掲の検出と、引用が原文の部分文字列かの照合も決定的に書ける。v1 のスクリプトには含めない。
  - Tang et al. の無効理由を検証に使い、要求の変更、早期終了、見えない文脈に依存するものを網羅度の分母から除く。数える単位はエピソードとし、サイドチェーンの user のターンは数えない。
  - Tang et al. に無い段として、現在の AGENTS.md と `knowledge/` を判定に渡し、「記載あり・遵守で解消」「記載あり・守られず」「記載なし」「判定不能」に分ける（FR-14）。「記載あり・守られず」は網羅の不足ではないので、網羅度の分母から外す。
  - 複数のセッションで繰り返される訂正を、欠落の候補として優先する（FR-15）。
  - 判定の一部（30〜50 件）を人手で確かめる。抽出器の評価として ER-5 に置いた。
- **要件への反映**：FR-13、FR-14、FR-15、FR-23（最初のアダプタを Claude Code の形式にする）、ER-5（参考となる適合率の水準）。
- **段階**：v1（ER-5 は後の段階）。

### 4.2 Agrawal & Agrawal

- **書誌**：Agrawal, Agrawal. *Nothing to Comply With.* NeurIPS 2026 Workshop. URL は未記録。
- **要点**：中断のメッセージのうち、規則として判定できる具体的な禁止は 4.4% だった。
- **要件への反映**：FR-13。訂正の文から規則を直接取り出さず、訂正の前後の行動の変化から主張を組み立てる。FR-15 で、欠落の候補は提案にとどめる。
- **段階**：v1。

### 4.3 Majgaonkar et al.

- **書誌**：Majgaonkar et al. 題名は未記録。https://arxiv.org/abs/2511.00197
- **要点**：失敗した軌跡は長く、ばらつきが大きい。
- **要件への反映**：FR-13 でループを詰まりの候補にすることの裏付け。閾値は OpenHands の値をとった。
- **段階**：根拠のみ。

### 4.4 Ehsani et al.、Nakashima et al.

- **書誌**：Ehsani et al. MSR 2026. 題名は未記録。https://arxiv.org/abs/2601.15195 。Nakashima et al. 題名は未記録。https://arxiv.org/abs/2602.04226
- **要点**：却下された PR の 67.9% には、明示的なフィードバックが無い。
- **要件への反映**：FR-11。差し戻しを結果変数にするのは、理由が書かれたものに限る。
- **段階**：後の段階。

### 4.5 Ko et al.、LaToza & Myers、Sillito et al.

- **書誌**：Ko, DeLine, Venolia. ICSE 2007. LaToza, Myers. PLATEAU 2010. Sillito et al. FSE 2006. 題名と URL は未記録。
- **要点**：Ko et al. は開発者の情報ニーズを 21 の型に分け、答えが得られず保留された探索は「なぜ」「何をするはずか」「原因」だった。LaToza & Myers と Sillito et al. でも、答えにくい問いは意図と設計の理由が最も多い。
- **要件への反映**：§5.5 で `rationale` と `pitfall` の価値が高くなりやすいことの根拠。FR-15 の後の段階で、網羅度を問いの種類で層に分ける。
- **段階**：後の段階。

### 4.6 AdDoc

- **書誌**：Dagenais, Robillard. IEEE TSE 2014. 題名と URL は未記録。
- **要点**：文書が参照するコード要素のパターンに合う、新しい要素を推薦する。文書の変更の 50% 以上は既存のパターンに関係する。
- **要件への反映**：FR-15 の後の段階。ナレッジが列挙している種類の要素のうち新しく加わったものを、ログを使わずに欠落の候補として出す。
- **段階**：後の段階。

### 4.7 Aranda & Venolia

- **書誌**：Aranda, Venolia. *The Secret Life of Bugs: Going Past the Errors and Omissions in Software Repositories.* ICSE 2009. https://www.microsoft.com/en-us/research/publication/the-secret-life-of-bugs-going-past-the-errors-and-omissions-in-software-repositories/
- **要点**：リポジトリの電子的な記録は不完全で、誤りを含む。
- **要件への反映**：ER-5、ER-6。抽出器の結果をそのまま正解にせず、評価と見逃しの補正を求める根拠。網羅度の定義そのものの根拠ではない。
- **段階**：後の段階。

---

## 5. 指標の評価

### 5.1 将来のラベルの漏れ

- **書誌**：Jimenez et al. FSE 2019. Falessi et al. ACM TOSEM 2022（https://arxiv.org/abs/2105.12372）. Cabral et al. ICSE 2019. 題名は未記録。
- **要点**：将来に判明するラベルが学習や評価に漏れること、後で見つかる欠陥のせいで負例が誤ってラベルされること、検証の遅れ（verification latency）を、大規模な実証で示した。
- **要件への反映**：ER-1 で、t の時点で観測できたラベルだけを使い、t から待機期間 W 以内の未修正を負例に入れない。FR-7 の W。
- **段階**：後の段階。

### 5.2 打ち切りと較正の指標

- **書誌**：Graf et al. 1999（IPCW Brier）. Dimitriadis et al. PNAS 2021（CORP）. 題名と URL は未記録。
- **要点**：Graf et al. は、打ち切りに対応した Brier スコアを示した。Dimitriadis et al. は ECE が不安定であることを示し、PAV による安定な誤較正の指標（CORP の MCB）を示した。どちらも標準ライブラリで書ける。
- **要件への反映**：ER-2 の指標を、IPCW Brier、CORP の MCB、AUROC にした。
- **段階**：後の段階。

### 5.3 ExpeL

- **書誌**：ExpeL. AAAI 2024. 著者、題名、URL は未記録。
- **要点**：エージェントが得た洞察を ADD、EDIT、UPVOTE、DOWNVOTE の操作で更新し、重要度を数で持つ。
- **要件への反映**：ER-2 のベースライン (d)（賛成と反対の数のカウンタ）。
- **段階**：後の段階。

### 5.4 LLM の judge の偏り

- **書誌**：Wataoka et al. 2024. 題名は未記録。https://arxiv.org/abs/2410.21819 。Panickssery et al. NeurIPS 2024. 題名は未記録。https://arxiv.org/abs/2404.13076 。Roytburg et al. ICML 2026. 題名は未記録。https://arxiv.org/abs/2601.22548
- **要点**：judge はパープレキシティの低い（見慣れた）出力を高く評価する（Wataoka et al.）。judge は自分の出力を好み、この偏りは判定の不確かな項目に集中する（Panickssery et al.、Roytburg et al.）。
- **要件への反映**：FR-10。価値を LLM の採点で決めない。採点は一般論を高く見る方向に偏る。ER-7。judge どうしの判定が割れた項目を人間のスポットチェックに回す。
- **段階**：v1（FR-10）、後の段階（ER-7）。

---

## 6. 実務の事例

### 6.1 アンカーとメタデータの置き場所（精読）

コードに結びつけた文書の商用実装、要求工学のリンク管理、Claude Code のメモリ、既存の注記の記法、OKF を、主張ごとのメタデータをどこに置くかという問いで読んだ。

- **書誌**：
  - Swimm. *How does Swimm's Auto-sync feature work.* https://swimm.io/blog/how-does-swimm-s-auto-sync-feature-work/
  - IBM Engineering Lifecycle Management. *Link validity.* URL は未記録。関連する研究として Cleland-Huang et al. IEEE TSE 2003（題名と URL は未記録）。
  - Claude Code. Memory のドキュメント. https://code.claude.com/docs/en/memory
  - g3doc の freshness の注記、markdown-link-check、Vale. URL は未記録。
  - Open Knowledge Format. *SPEC.md*（v0.2、2026-12-11 に取得）. https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md
- **要点**：
  - Swimm の現行の `sw.md` は、本文中のタグで結びつける。`<SwmSnippet path line>` は開始行と元のコード、`<SwmToken path pos line-data>` は行の原文を保存し、`<SwmPath>` はパスを指す。現行の形式はコミットも blob のハッシュも持たない。旧形式は frontmatter の `file_blobs` にパスと blob の SHA を持っていた。
  - Swimm は、行のマーカー、行番号、トークンの参照、変更量、ファイルの履歴で要素を再特定し、全履歴を要する（浅いクローンでは動かない）。変更が無いかスコアが閾値を超えれば自動で同期し、トークンとパスの改名は 1 対 1 で置き換える。閾値未満と削除は人に再選択を求める（"We'd rather ask you to reselect a snippet than offer a strange suggestion."）。CI の検査が失敗すると、PR をブロックするか issue を作る。
  - IBM ELM は、リンクが新規か不明のとき、またはリンクでつながる成果物のどちらかの内容が変わったときにリンクを suspect にし、valid か invalid は人が設定する。判定は「版 X の内容、リンクの種別、版 Y の内容」に紐づき、内容が元に戻れば前の判定を再利用する。
  - Claude Code のドキュメント（原文）："Block-level HTML comments (`<!-- maintainer notes -->`) in CLAUDE.md files are stripped before the content is injected into Claude's context. … Comments inside code blocks are preserved. When you open a CLAUDE.md file directly with the Read tool, comments remain visible." 除去が明記されているのは CLAUDE.md だけで、Read で読む `knowledge/*.md` では HTML コメントもトークンを消費する。MEMORY.md は先頭 200 行か 25KB まで読まれ、CLAUDE.md は 200 行未満が推奨される。InstructionsLoaded フックがある。
  - Claude Code の `/doctor prompt-audit` が、存在しない参照、古い指示、矛盾を探すと記録されているが、未確認である。確かめられれば、FR-4 との重なりと、コミットを基準にしたドリフトという本スキルの差を切り分ける材料になる。
  - 既存の記法：g3doc の `<!--* freshness: {owner: '...' reviewed: 'yyyy-mm-dd'} *-->`、markdown-link-check の `<!-- markdown-link-check-disable -->`、Vale の `<!-- vale off -->`。
  - OKF v0.2 の concept は、frontmatter に `generated {by, at}`、`verified {by, at}` のリスト、`status`、`stale_after`、`sources`（`resource` が必須、`id` は任意）を持つ。主張単位の出典は脚注で示し、"The footnote label is the join key into `sources`" とされる。節単位のメタデータは無く、信用のスコアは保存しない。v0.1 から v0.2 への破壊的変更として、`timestamp` が `generated.at` に、本文の `# Citations` が `sources` に移った。2026-12-11 の時点で、knowledge-maintenance の `references/okf-spec.md` とこのリポジトリの `knowledge/` は v0.1 の形式である。
  - 置き場所の比較：解析のしやすさはどの案も同等である。差は、主張の編集、移動、削除でメタデータが一緒に動くかと、PR の衝突が局所的かにある。frontmatter は OKF の `verified` と整合し本文を汚さないが、主張から離れて孤立し、衝突が集中し、AGENTS.md と CLAUDE.md では前提にできない。HTML コメントは主張と一緒に動き、衝突が局所的で、描画では見えないが、除去が明記されているのは CLAUDE.md だけで、Read で読む knowledge では 1 主張あたり数十トークンを消費する。別ファイルの JSON はコンテキストのトークンを消費しないが、文言を直すと対応が切れ、衝突が増える。どの案でも、squash や rebase で検証のコミットが辿れなくなる。
- **設計に移した規則**：
  - メタデータは、主張の文末の脚注の参照と、行頭の定義 1 行に置く（§5.1）。AGENTS.md と CLAUDE.md にも同じ書き方が使え、標準ライブラリで 1 行単位に読み書きでき、衝突はその行で済む。OKF v0.2 の `sources` に置くと frontmatter の入れ子を書き換えることになるので使わない。OKF v0.2 も主張単位の出典は脚注で示している。
  - 検証の記録には、コミットとアンカーの内容のハッシュ（digest）の両方を持つ（§5.4）。digest は squash や rebase の後も働き、内容が元に戻れば前の照合が有効になる。IBM ELM の判定の再利用と、Swimm の旧形式の blob のハッシュと同じ考え方である。
  - 確信できない変更を人に戻す Swimm の方針に対して、本スキルではエージェントが差分を読んで偽と確かめた主張を直し、確かめていない主張の削除だけを利用者に確認する（FR-6、NFR-6）。
  - ドリフトの計測には検証のコミットまで辿れる履歴が要る（NFR-2）。CI では全履歴を取得する（FR-19 の後の段階）。
- **要件への反映**：§5.1、§5.4、FR-6、FR-19、NFR-2、NFR-6。
- **段階**：v1。

### 6.2 Software Engineering at Google の 10 章

- **書誌**：*Software Engineering at Google*, 10 章. 著者と URL は未記録。
- **要点**：文書に freshness の注記（owner と reviewed の日付）を付け、3 か月ごとに催促する。所有者のいない文書は古くなる。社内 wiki（GooWiki）の約 90% は、数か月の間、閲覧も更新もされなかった。文書の正確さと鮮度の計測には、ツールが追いついていないとされる。
- **要件への反映**：§1.2（人間が管理しても劣化する）。ER-2 のベースライン (b)（経過日数だけのモデル）。
- **段階**：根拠のみ（ベースラインは後の段階）。

### 6.3 Docable、rustdoc の doc tests

- **書誌**：Mirhosseini, Parnin. ESEC/FSE 2020（Docable）. 題名と URL は未記録。rustdoc の doc tests. URL は未記録。
- **要点**：チュートリアルのうち、そのまま実行できたのは 26%（注釈を加えた後で 52.3%）だった。
- **要件への反映**：§5.3。コマンドによる check の結果は通過、反証、実行不能の 3 値になり、実行不能を反証に数えるわけにはいかない。v1 は check を宣言的な文字列に限ったので、結果は通過か反証のどちらかになる。
- **段階**：v1。

### 6.4 Fitness function、ArchUnit

- **書誌**：*Building Evolutionary Architectures*（fitness function）、ArchUnit. 著者と URL は未記録。
- **要点**：設計の規則を CI のテストとして書く。
- **要件への反映**：FR-20 で、主張をテストや lint に昇格させる提案の雛形にする。
- **段階**：後の段階。

### 6.5 ADR と knowledge vaporization

- **書誌**：Nygard 2011（ADR）. Jansen, Bosch. WICSA 2005. 題名と URL は未記録。
- **要点**：受理した ADR は書き換えず、superseded として新しい ADR で置き換える。設計の知識の蒸発（knowledge vaporization）を論じる。
- **要件への反映**：§5.5 の `rationale` は書き換えず、新しい主張で置き換える。
- **段階**：根拠のみ。

### 6.6 エージェント製品のナレッジ機能

- **書誌**：Devin Knowledge、Windsurf Memories、Cline Memory Bank、Kiro steering、Codex の AGENTS.md. URL は未記録。
- **要点**：どれも古いナレッジを自動では検知しない。Kiro は解決できない `#[[file:]]` の参照に印を付ける。Codex は AGENTS.md を合計 32 KiB で打ち切る。
- **要件への反映**：FR-2 の後の段階。読み込みの上限を超えて読まれない記述を、決定的に検査する。
- **段階**：後の段階。
