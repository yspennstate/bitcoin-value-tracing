# Tracing value on account ledgers and across assets: what is published

Descriptions follow the abstracts unless the paper's text is given as the source
of a setting. "Code" is the repository the paper itself points to, as of December
2026; "none linked" means the paper gives none of its own, not that none exists.
An entry without a code line says nothing about code.

## 1. Marking rules

- M. Möser, R. Böhme, D. Breuker, *Towards risk scoring of Bitcoin
  transactions*, Financial Cryptography and Data Security Workshops, LNCS (2014)
  16-32, doi:10.1007/978-3-662-44774-1_2. Defines the *poison* and *haircut*
  (proportional) blacklisting policies and mentions first-in-first-out as a
  further option. Code: none linked.
- R. Anderson, I. Shumailov, M. Ahmed, *Making Bitcoin legal*, Security
  Protocols XXVI, LNCS (2018) 243-253, doi:10.1007/978-3-030-03251-7_29. Argues
  for *first in, first out*, following Clayton's case (1816), and compares it with
  haircut tainting on Bitcoin. Code: the authors propose to release their tracing
  software; the paper gives no link.
- T. Tironsakkul, M. Maarek, A. Eross, M. Just, *Probing the mystery of
  cryptocurrency theft: an investigation into methods for taint analysis*,
  arXiv:1906.05754 (2019). Adds *last in, first out* and TIHO (taint in, highest
  out: tainted input goes to the largest outputs first) and an evaluation
  framework on two Bitcoin thefts. TIHO is the rule called "marked-to-largest"
  here. Code: none linked.
- T. Tironsakkul, M. Maarek, A. Eross, M. Just, *Tracking mixed bitcoins*,
  arXiv:2009.14007 (2020). Taint analysis on addresses to follow value through
  mixers. Code: none linked.
- M. Ahmed-Rengers, I. Shumailov, R. Anderson, *Tendrils of crime: visualizing
  the diffusion of stolen bitcoins*, arXiv:1901.01769 (2019). A graph model and
  visualisations of where stolen coins go. Code: github.com/TaintChain.
- U. Hercog, A. Povše, *Taint analysis of the Bitcoin network*, arXiv:1907.01538
  (2019). An address-level taint score, TaintRank. Code: none linked.
- C. Kosyfaki, N. Mamoulis, *Provenance in temporal interaction networks*,
  arXiv:2110.05041 (2021). Tracks where the quantity held at a vertex came from
  under several selection policies, among them order of receipt and proportional
  selection. Code: none linked.

These rules are written for transactions with several inputs and outputs, or for
quantities moving on a network. Putting them on an account ledger needs a choice
about what an "input" and an "output" are; ours is stated in the README.

## 2. Ranking by personalised PageRank and local push

- R. Andersen, F. Chung, K. Lang, *Local graph partitioning using PageRank
  vectors*, FOCS (2006) 475-486, doi:10.1109/FOCS.2006.44. The local push
  approximation that later tracing methods build on.
- H. Zhang, P. Lofgren, A. Goel, *Approximate personalized PageRank on dynamic
  graphs*, KDD (2016) 1315-1324, doi:10.1145/2939672.2939804, arXiv:1603.07796.
  Keeps forward and reverse push vectors up to date as edges arrive. Code: none
  linked.
- Z. Wu, J. Liu, J. Wu, Z. Zheng, T. Chen, *TRacer: scalable graph-based
  transaction tracing for account-based blockchain trading systems*, IEEE Trans.
  Information Forensics and Security 18 (2023) 2609-2621,
  doi:10.1109/TIFS.2023.3266162, arXiv:2201.05757. Local push that respects time
  and token type and redirects the score through swaps (TTR). Code:
  github.com/wuzhy1ng/BlockchainSpider.
- Y. Samadi, H. Dong, X. Xia, *MPOCryptoML: multi-pattern based off-chain crypto
  money laundering detection*, arXiv:2508.12641 (2025). A detector aimed at
  several laundering patterns at once. Code: none linked.

## 3. Flow and dense subgraphs

- C. Kosyfaki, N. Mamoulis, E. Pitoura, P. Tsaparas, *Flow computation in
  temporal interaction networks*, arXiv:2003.01974 (2020). Greedy versus maximum
  flow when every edge has a time. Code:
  github.com/ChrysanthiKosifaki/FlowComputation.
- X. Li, S. Liu, Z. Li, X. Han, C. Shi, B. Hooi, H. Huang, X. Cheng,
  *FlowScope: spotting money laundering based on graphs*, AAAI 34 (2020)
  4731-4738, doi:10.1609/aaai.v34i04.5906. Greedy peeling for a dense
  source-middle-destination flow; the paper sets its one constant to 4. Code:
  github.com/aplaceof/FlowScope.
- D. Lin, J. Wu, Y. Yu, Q. Fu, Z. Zheng, C. Yang, *DenseFlow: spotting
  cryptocurrency money laundering in Ethereum transaction graphs*, ACM Web
  Conference (2024) 4429-4438, doi:10.1145/3589334.3645692. Dense subgraphs
  followed by maximum flow to trace from them.
- X. Sun, J. Zhang, Q. Zhao, S. Liu, J. Chen, R. Zhuang, H. Shen, X. Cheng,
  *CubeFlow: money laundering detection with coupled tensors*, arXiv:2103.12411
  (2021). Flow-based dense block detection with transaction attributes. Code: a
  notebook in github.com/stair-team/spartan2-tutorials.
- T. Chen, C. Tsourakakis, *AntiBenford subgraphs: unsupervised anomaly detection
  in financial networks*, KDD (2022) 2762-2770, doi:10.1145/3534678.3539100,
  arXiv:2205.13426. Dense subgraphs whose amounts depart from Benford's law.
  Code: github.com/tsourakakis-lab/antibenford-subgraphs.
- J. Jiang, Y. Zhao, L. Xu, B. Choi, B. He, S. Sun, J. Chen, *Efficient densest
  flow queries in transaction flow networks*, arXiv:2602.15773 (2026). Densest
  flow between given source and sink sets. Code: none linked.
- C. Akcora, S. Purusotham, Y. Gel, M. Krawiec-Thayer, M. Kantarcioglu, *How to
  not get caught when you launder money on blockchain?*, arXiv:2010.15082
  (2020). Argues that a few simple strategies defeat most detection tools. Code: none linked.

## 4. Learned and semantic methods on account chains

- H. Xing, G. Jin, B. Fu, Y. Li, B. Niu, X. Fan, *Tracing money laundering across
  DeFi, bridges, and mixers on Ethereum*, arXiv:2610.32210 (2026). Recovers the
  asset paths inside a transaction and follows funds through bridges and mixers
  (FPTracer). Code: none linked.
- H. Wu, H. Wang, S. Li, Y. Wu, M. Fan, T. Liu, X. Luo, *Tracing the shadows:
  automatic tracking and analysis of crypto money laundering via transaction
  semantic analysis*, arXiv:2607.18869 (2026). Tracing that uses the intent of
  DeFi transactions (AMLGuard). Code: none linked.
- Q. Fu, A. Deppeler, J. Liu, Y. Liu, S. Pan, Q. Wang, W. Wang, T. H. Yuen,
  *FlowShield: cryptocurrency anti-money laundering with transaction semantics
  parsing and fund flow tracking*, arXiv:2608.17355 (2026). Code: none linked.
- Q. Fu, H. Zheng, Y. Lei, Y. Xiang, Q. Wang, Y. Zhang, S. Chen, A. Deppeler,
  J. Liu, Z. Liu, T. H. Yuen, *AMLBench: a real-incident benchmark for agentic
  blockchain anti-money laundering*, arXiv:2611.02530 (2026). Language-model
  agents tracing 24 real cases. Code: none linked.
- X. Yu, H. Geng, W. Knottenbelt, *ABF-Bench: a verifiable benchmark for agentic
  blockchain forensics*, arXiv:2610.23656 (2026). Code: none linked.
- C. Bellei, M. Xu, R. Phillips, T. Robinson, M. Weber, T. Kaler, C. Leiserson,
  Arvind, J. Chen, *The shape of money laundering: subgraph representation
  learning on the blockchain with the Elliptic2 dataset*, arXiv:2404.19109
  (2024). Labelled Bitcoin subgraphs. Code: github.com/MITIBMxGraph/Elliptic2.
- D. Lin, J. Wu, Q. Yuan, Z. Zheng, *T-EDGE: temporal weighted multidigraph
  embedding for Ethereum transaction network analysis*, Frontiers in Physics 8
  (2020), doi:10.3389/fphy.2020.00204.

## 5. Cross-chain and bridge tracing

- H. Yousaf, G. Kappos, S. Meiklejohn, *Tracing transactions across
  cryptocurrency ledgers*, USENIX Security (2019), arXiv:1810.12786. Links
  trades through an exchange service across eight chains. Code: none linked.
- T. Yan, C. Huang, C. Tessone, *Tracing cross-chain transactions between
  EVM-based blockchains: an analysis of Ethereum-Polygon bridges*,
  arXiv:2504.15449 (2025). Matches by sender address, time, value and token. Code: none linked.
- D. Lin, J. Wu, Y. Su, Z. Zheng, Y. Nan, Q. Zhang, B. Song, Z. Zheng,
  *CONNECTOR: enhancing the traceability of decentralized bridge applications via
  automatic cross-chain transaction association*, IEEE TIFS 20 (2025) 7588-7601,
  doi:10.1109/TIFS.2025.3588249, arXiv:2409.04937. Matching from bridge contract
  traces and logs. Code: github.com/Connector-Tool.
- D. Lin, Z. Zheng, J. Wu, J. Yang, K. Lin, H. Xiao, B. Song, Z. Zheng, *Track
  and trace: automatically uncovering cross-chain transactions in the
  multi-blockchain ecosystems*, IEEE Trans. Services Computing 18 (2025)
  4291-4303, doi:10.1109/TSC.2025.3618729, arXiv:2504.01822. Code:
  github.com/Connector-Tool/ABCTracer.
- H. Liang, Y. Duan, X. Su, X. Li, Y. Liu, Y. Tian, F. Xu, S. Zhong, *ConneX:
  automatically resolving transaction opacity of cross-chain bridges for
  security analysis*, arXiv:2511.01393 (2025). Code: an anonymous repository is
  linked (not reachable in December 2026).
- D. Lin, H. Xiao, Z. Li, X. Luo, J. Chen, J. Wu, Z. Zheng, *Bridging the
  opacity: evidence-backed cross-chain transaction correspondence reconstruction
  across heterogeneous blockchains*, arXiv:2609.18158 (2026). Bridges across
  EVM, Bitcoin and Solana: hard identifiers first, soft clues only when needed.
  Code: none linked.
- W. Dou, Z. Che, M. Shen, H. Du, Q. Li, Y. Qiang, *Heterogeneous cross-chain
  transaction tracing for Solana bridges via candidate-set selective decision*,
  arXiv:2609.11413 (2026). Code: none linked.
- H. Zheng, Q. Fu, J. Liu, Q. Wang, W. Wang, T. H. Yuen, *SoK: cross-chain
  transaction identification and matching*, arXiv:2608.17532 (2026). A survey:
  identifier matching, field constraints, model-assisted matching.
- J. Zhang, J. Gao, Y. Li, Z. Chen, Z. Guan, Z. Chen, *Xscope: hunting for
  cross-chain bridge attacks*, ASE (2022), doi:10.1145/3551349.3559520; and D.
  Lin, S. Lu, Z. Liu, J. Wu, J. Fang, J. Su, B. Song, Q. Xia, Z. Zheng,
  *BridgeShield*, arXiv:2508.20517. Both detect attacks on bridges rather than
  trace funds.

## 6. Address clustering and mixers

- S. Meiklejohn, M. Pomarole, G. Jordan, K. Levchenko, D. McCoy, G. Voelker,
  S. Savage, *A fistful of bitcoins*, IMC (2013) 127-140,
  doi:10.1145/2504730.2504747. Clustering Bitcoin addresses by shared control.
- F. Victor, *Address clustering heuristics for Ethereum*, Financial
  Cryptography (2020) 617-633, doi:10.1007/978-3-030-51280-4_33. Deposit address
  reuse, airdrop participation and token authorisations. Code:
  github.com/etherclust/etherclust.
- F. Béres, I. A. Seres, A. Benczúr, M. Quintyne-Collins, *Blockchain is watching
  you: profiling and deanonymizing Ethereum users*, IEEE DAPPS (2021) 69-78,
  doi:10.1109/DAPPS52256.2021.00013, arXiv:2005.14051. Includes heuristics that
  link mixer deposits to withdrawals. Code:
  github.com/ferencberes/ethereum-privacy.
- Z. Wang, S. Chaliasos, K. Qin, L. Zhou, L. Gao, P. Berrang, B. Livshits,
  A. Gervais, *On how zero-knowledge proof blockchain mixers improve, and worsen
  user privacy*, ACM Web Conference (2023) 2022-2032,
  doi:10.1145/3543507.3583217, arXiv:2201.09035. Measured shrinking of mixer
  anonymity sets. Code: none linked.
- M. Wu, W. McTighe, K. Wang, I. A. Seres, N. Bax, M. Puebla, M. Mendez,
  F. Carrone, T. De Mattey, H. Demaestri, M. Nicolini, P. Fontana, *Tutela: an
  open-source tool for assessing user-privacy on Ethereum and Tornado Cash*,
  arXiv:2201.06811 (2022). Code: github.com/TutelaLabs/tutela-app.
- H. Du, Z. Che, M. Shen, L. Zhu, J. Hu, *Breaking the anonymity of Ethereum
  mixing services using graph feature learning*, IEEE TIFS 19 (2024) 616-631,
  doi:10.1109/TIFS.2023.3326984. A graph neural network for linking mixer
  addresses.
- Q. Fu, H. Zheng, X. Xiong, J. Liu, Y. Liu, S. Pan, Q. Wang, W. Wang, Z. Wang,
  T. H. Yuen, *How attackers launder funds through mixers: characterization and
  detection on Ethereum*, arXiv:2609.27807 (2026). The paper gives an anonymous
  repository for data and code (anonymous.4open.science/r/MixGuard-62A3), not
  reachable in December 2026.
- K. Huseynov, A. Shahzaib, I. A. Seres, J. Tapolcai, *A tattered cloak of
  invisibility: measuring anonymity loss in Railgun on Ethereum*,
  arXiv:2606.25926 (2026). Timing, address reuse, graph proximity and amount
  patterns. Code: github.com/c0rt3x1337x/railgun_deanonymization.

## 7. Chains built to resist tracing

- M. Möser, K. Soska, E. Heilman, K. Lee, H. Heffan, S. Srivastava, K. Hogan,
  J. Hennessey, A. Miller, A. Narayanan, N. Christin, *An empirical analysis of
  traceability in the Monero blockchain*, PoPETs 2018(3) 143-163,
  doi:10.1515/popets-2018-0025, arXiv:1704.04299. Code: none linked. Weaknesses of early decoy
  selection; statements about the transactions studied, not about the protocol
  today.
- A. Kumar, C. Fischer, S. Tople, P. Saxena, *A traceability analysis of Monero's
  blockchain*, ESORICS (2017) 153-173, doi:10.1007/978-3-319-66399-9_9.
- G. Kappos, H. Yousaf, M. Maller, S. Meiklejohn, *An empirical analysis of
  anonymity in Zcash*, USENIX Security (2018), arXiv:1805.03180. Usage patterns
  can shrink the shielded pool's anonymity set; careful use remains possible.
  Code: github.com/manganese/zcash-empirical-analysis.

## What was reproduced here, and what was not

Implemented: the five marking rules of section 1; TTR (Algorithm 1 of the TRacer
paper), with plain local push as a baseline; FlowScope; and temporal maximum
flow. Bridge matching and the mixer heuristics are simple versions of the ideas
in sections 5 and 6.

Not reproduced: the learned classifiers and the language-model agents. They need
labelled real cases or a commercial model, and this study uses only generated
ledgers. Nothing here says how they would compare.
