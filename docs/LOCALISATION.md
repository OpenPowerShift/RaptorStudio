# UI localisation

## Choice: Qt Linguist (`.ts` → `.qm`)

RAPTOR Studio uses Qt's own translation system: source strings go through
`QCoreApplication.translate`, catalogues are edited in Qt Linguist, and the
compiled `.qm` file is loaded at start-up. It is the best fit because it is
already in the Qt runtime, understands message contexts, and shipped with
the compiler (`pyside6-lrelease`). RAPTOR's ribbon strings are data, so a
repository generator emits the `.ts` instead of `lupdate`.

### Compared with the alternatives

| System | Example | Strength | Why not here |
|---|---|---|---|
| **Qt Linguist** | `tr("Model", "Page")` → `Modelo`; `.ts` `<message><source>Model</source><translation>Modelo</translation></message>` | Native to Qt; contexts, plurals, numerus; graphical editor; no runtime dependency | Requires a catalogue for every string and a compile step |
| **GNU gettext** | `_("Model")`; `.po` `msgid "Model"` / `msgstr "Modelo"` | Standard in Python, excellent tooling, docs and CLI share it | Qt widgets need an adapter; context/plural handling is weaker for UI |
| **Project Fluent** | `model = Modelo`; `msg("model")` in code | Excellent gender/plural/select expressions; translator-friendly syntax | Extra runtime dependency; no native Qt integration or Linguist workflow |
| **JSON/YAML dictionaries** | `{"Model": "Modelo"}` | Trivial to start | No contexts, plurals, comments or translator tooling; becomes unmaintainable |

The choice is deliberately the one with the fewest moving parts in a Qt
application. A future CLI/help catalogue can share the same locale codes;
the GUI does not need a second runtime.

## Two source kinds, one catalogue

The GUI has two kinds of English text, and the generator
(`tools/gen_locale_catalogue.py`) collects both into one `.ts`:

1. **Data-driven chrome** — `CommandSpec.text`, page and group titles.
   `pyside6-lupdate` cannot see these; they are read from
   `raptor/gui/command_table.py` and translated where the registry builds
   the `QAction`s and the ribbon pages (`Page`, `Group`, `Command`
   contexts).
2. **Ordinary widget literals** — `QLabel("Recent")`, `setToolTip("...")`,
   `QPushButton("Open")`, `addTab(..., "Overview")`, file-dialog captions,
   `QMessageBox` titles and bodies. The generator scans `raptor/gui` with
   `ast` and writes them to the `Gui` context. Explicit `tr()` calls keep
   their named context (`Command search`, ...).

Only `raptor/gui` is scanned. The documentation book and the MCP server
are deliberately outside the boundary: their English is not translated.

## How ordinary widgets get translated

Remembering to wrap a thousand literal call sites is fragile. Instead,
`i18n.translate_widgets(root)` walks a widget tree once and translates the
chrome properties in place: window titles, label/button/check-box/group-box
text, tab titles, combo entries, placeholders, tooltips, status tips and
`QAction` text/tooltips. Each object keeps its English source on itself, so
the pass is idempotent and switching language (or back to English) restores
the source instead of translating a translation.

The pass runs:

* at the end of `MainWindow.__init__`, covering the ribbon, docks, run
  panel, results and inspector;
* in `modality.exec_dialog` for every modal dialog that uses the standard
  seam, plus the few dialogs that execute themselves
  (`i18n.exec_translated`);
* when the lazily-built File view (`Backstage`) is constructed;
* when a context menu is shown;
* on the first focus of any other window (a `focusChanged` hook), without
  an application-wide event filter — that filter saw QtWebEngine's internal
  objects and segfaulted (#142).

Status messages go through `i18n.TranslatingStatusBar`: a static message
with a catalogue entry is translated; an f-string with runtime values is
left as written rather than half-substituted.

## What is translated now

- **Brazilian Portuguese (`pt_BR`)**, **Simplified Chinese (`zh_CN`)** and
  **Japanese (`ja`)** ship the full GUI catalogue: ribbon, File
  view/backstage, Preferences, About/Issues/dialogs, import/export, pools,
  phases, Run panel, Inspector, results tabs, menus, buttons, tooltips and
  status messages. The source stays English.
- Runtime-generated chrome is catalogued too: the Backstage tips and
  example descriptions; the Results summary paragraph, metric cards and
  health legend; the Final Results heading and notes; the Drivers
  headings and footer; the Event Log headers and run selector; the
  status-bar cores chip and run clock; and the Failure Effects section
  headings and help. These are built from `i18n.tr` templates or from
  sources listed in `i18n.dynamic_sources()`, so a catalogue can translate
  them without a widget-tree pass.
- Preference: **Appearance ▸ Language**, `System language` or a shipped
  catalogue. A change applies on the next launch; the label includes the
  translated/total count whenever a catalogue is partial, so partial work
  is never presented as complete.
- Qt's own standard buttons and file dialogs follow the language too
  (`qtbase_pt_BR.qm`, `qtbase_zh_CN.qm`, `qtbase_ja.qm`), and the installer
  bundles all the catalogues.
- The settings key is `appearance/language`; the CLI writes the same
  QSettings file as the GUI:

  ```sh
  raptor config set appearance/language pt_BR
  raptor config set appearance/language zh_CN
  raptor config set appearance/language ja
  ```

- Source catalogues: `raptor/gui/locale/raptor_pt_BR.ts`,
  `raptor/gui/locale/raptor_zh_CN.ts` and `raptor/gui/locale/raptor_ja.ts`;
  compiled: `raptor_pt_BR.qm`, `raptor_zh_CN.qm`, `raptor_ja.qm`. Coverage is reported by
  `python tools/gen_locale_catalogue.py raptor/gui/locale/raptor_pt_BR.ts --coverage`
  and by `raptor.gui.i18n.coverage_report()`.

## Adding or updating a language

Generate the catalogue (the generator keeps existing translations, adds
unfinished entries for new strings, and seeds them from
`tools/locale_<code>.json`):

```sh
for code in pt_BR zh_CN ja; do
  python tools/gen_locale_catalogue.py \
      raptor/gui/locale/raptor_$code.ts --write
  pyside6-lrelease raptor/gui/locale/raptor_$code.ts \
                    -qm raptor/gui/locale/raptor_$code.qm
done
```

`--check` is the CI gate for a stale catalogue. Keep the locale code in the
file name (`raptor_<code>.qm`); `available_locales()` discovers it.

Adding a language is: add an entry to `i18n._SUPPORTED`, generate its `.ts`,
translate it (in Qt Linguist or in `tools/locale_<code>.json`), release the
`.qm`, and add the code to the tests.

Plurals use Qt's numerus form:

```python
qt_plural("Run", "%n run", "%n runs", count)
```

`qt_plural` is a thin wrapper over `QCoreApplication.translate`; a
catalogue entry for a numerus message needs `<numerusform>` children.

## Remaining gaps

- F-strings with runtime values (file names, counts, element names) are
  translated only where the GUI composes the sentence from a catalogued
  template (`i18n.tr("{count} runs...")`, `i18n.translate_source()` for a
  dynamic source). Text the engine or API writes itself — report row
  labels, Advisor findings, engine state values, manifest keys such as
  `event_log` — stays English.
- Dynamic data displayed in a label that exactly matches a UI source string
  can be translated by the tree pass (for example a block named "Model");
  this is rare and harmless, but it is why the pass only runs once per
  window.
- Documentation and MCP strings remain English by design.
- Do not machine-translate engineering terms without a reviewer: `MTBDE`,
  `spares`, `repair hold` and `duty cycle` have precise meanings in this
  domain. The `pt_BR` glossary uses *sobressalentes* for spares,
  *ciclo de trabalho* for duty cycle, and keeps acronyms such as MTBDE,
  BDD and RBD unchanged. The `zh_CN` glossary uses 备件, 工作系数 and keeps
  the same acronyms in Latin script. The `ja` glossary uses 予備品,
  デューティ比, ディペンダビリティ and the same Latin acronyms.

## pt_BR glossary and reviewer notes

`tools/locale_pt_BR.json` is the translation memory; one English source
string has one translation there. The `.ts` keeps a separate entry per Qt
context, so a context may be overridden by hand when the same English word
needs different Portuguese (for example *Run* the button vs *run* the
data row). Regeneration preserves those overrides.

| English | pt_BR | Note |
| --- | --- | --- |
| block / node / event / hierarchy | bloco / nó / evento / hierarquia | fixed domain nouns |
| run (noun) / to run | execução / executar | the results table's *Run* column is a noun; the catalogue has one entry, so it reads *Executar* |
| trial | ensaio | Monte Carlo replication, not *teste* |
| failure / repair | falha / reparo | the FEV command is *Reparar*; the engine state *Repairing* stays English |
| spare / sparing / spare pool | sobressalente / provisão de sobressalentes / pool de sobressalentes | *pool* is kept as the usual industry loanword |
| downtime | tempo de inatividade | the *down times* data file lists *instantes de inatividade* |
| dependability | dependabilidade | ABNT NBR 5462 term; distinct from *confiabilidade* (reliability) |
| PM | MP | *manutenção preventiva*; the acronym is kept |
| availability / target | disponibilidade / meta | |
| duty cycle | ciclo de trabalho | *rated duty* is *regime nominal* |
| canvas | diagrama | *tela* only for the screen (*na tela*, *tela cheia*) |
| model / template | modelo / modelo | ambiguous in English too; *modelo de bloco* and *modelos da biblioteca* disambiguate |
| stream (random) | fluxo | capacity *flow* is also *fluxo*; prefer *fluxo aleatório* when space allows |

Engine state names (`Running`, `Repairing`, `Idle`, `Done`) and the
`Start`/`End` node names stay English because the results, FEV and data
tables show them verbatim. Ribbon key tips are fixed letters in
`raptor/gui/key_tips.py` and are not translated; the File button is `F`,
so its tooltip says *Alt e depois F* even though the English source still
says *then E*.

## zh_CN glossary and reviewer notes

`tools/locale_zh_CN.json` is the translation memory, laid out like the
Portuguese one: one English source string, one Simplified Chinese
translation. Context-specific overrides live in the `.ts` and survive
regeneration. The catalogue follows mainland engineering usage and Qt's
standard button vocabulary.

| English | zh_CN | Note |
| --- | --- | --- |
| block / node / event / hierarchy | 块 / 节点 / 事件 / 层级 | fixed domain nouns |
| run (noun and verb) | 运行 | one word covers both, as in English |
| trial | 试验 | Monte Carlo replication, not 测试 |
| failure / repair | 故障 / 修复 | the FEV command is 修复 |
| spare / sparing / spare pool | 备件 / 备件配置 / 备件池 | |
| downtime / outage | 停机时间 / 停运 | downtime is the duration; an outage is the event |
| hold (repair / PM / logistics) | 等待 | 修复等待 / PM 等待 / 后勤保障等待 |
| dependability | 可信性 | distinct from 可靠性 (reliability) |
| PM | 预防性维修 (PM) | the acronym is kept after the first mention; its schedule is a PM 间隔, never a 频率 |
| availability / target | 可用性 / 目标 | the ladder is 固有可用性 / 可达可用性 / 使用可用性 |
| duty cycle | 工作系数 | a dimensionless multiplier; *rated duty* is 额定工作负荷 |
| hazard rate | 失效率 | distinct from 故障率 (failure rate) |
| criticality / RAW | 关键重要度 / 风险增加价值 | importance measures; acronyms stay Latin |
| logistics / LDT | 后勤保障 / 后勤保障延迟时间 | support (spares, crews, transport), not commercial freight |
| canvas | 画布 | 图 is the RBD drawing |
| model / template | 模型 / 模板 | |
| stream (random) | 流 / 随机流 | capacity *flow* is 流量 |
| link / weak link | 连接 / 薄弱环节 | the feature is 薄弱环节 |
| importance measures | 重要度度量 | Vesely–Fussell and Birnbaum stay Latin |

The engine writes state values (`Running`, `Repairing`, `Idle`, `Done`)
and the `Start`/`End` marker names into results, FEV and data-table cells
verbatim; those cells are not translated. Where the GUI uses the same
words as labels (the Inspector's node kind, the state legend) the
catalogue translates them, so the Inspector may read 开始/结束 while a
results table still says `Start`/`End`, exactly as in `pt_BR`. The File
button's key tip is still `F`, so the Chinese tooltip says *Alt，然后 F*
even though the English source says *then E*. Acronyms such as MTBDE,
MDT, MTTF, RBD, BDD, FEV and AWB are never transliterated.

## ja glossary and reviewer notes

`tools/locale_ja.json` is the translation memory, laid out like the
Portuguese and Chinese ones: one English source string, one Japanese
translation. Context-specific overrides live in the `.ts` and survive
regeneration. The catalogue uses natural technical Japanese for a desktop
engineering tool; commands are imperative and explanations use です・ます.

| English | ja | Note |
| --- | --- | --- |
| block / node / event / hierarchy | ブロック / ノード / イベント / 階層 | fixed domain nouns; イベント is the software/UI term (some FTA standards use 事象) |
| run (noun and verb) | 実行 | one word covers both |
| trial | 試行 | Monte Carlo replication |
| failure / repair | 故障 / 修復 | the FEV command is 故障させる |
| spare / sparing / spare pool | 予備品 / 予備品供給 / 予備品プール | sparing is the supply policy, not where spares are stored |
| downtime / outage | ダウンタイム / 停止事象 | downtime is the accumulated duration; an outage is the event |
| dependability | ディペンダビリティ | distinct from 信頼性 (reliability) |
| PM | 予防保全 (PM) | the acronym is kept after the first mention; its schedule is a PM 間隔 |
| availability / target | 可用性 / 目標 | the ladder is 固有可用性 / 達成可用性 / 運用可用性 |
| unavailability | 不稼働率 | the complement of 可用性; do not use 非可用性 |
| duty cycle | 負荷率 | a load multiplier relative to rated load; *rated duty* is 定格負荷 |
| hazard rate | ハザード率 | distinct from 故障率 (failure rate) |
| failure mean / repair mean | 平均故障時間 / 平均修復時間 | standard word order; the deviation is 故障時間の標準偏差 / 修復時間の標準偏差 |
| operating cost | 運用コスト | the cost-table column `Operating` is 運用費, not 稼働中 |
| maintenance state | 予防保全 | the FEV state is preventive maintenance; the analysis command stays 保全 |
| criticality / RAW | クリティカリティ重要度 / リスク増加価値 | importance measures; acronyms stay Latin |
| logistics / LDT | ロジスティクス / ロジスティクス遅延時間 | support timing (spares, crews, transport) |
| capacity / flow | 容量 / フロー | capacity is a throughput limit (処理能力); flow is a rate (流量) in the capacity analysis |
| canvas | キャンバス | 図 is the RBD drawing |
| model / template | モデル / テンプレート | |
| stream (random) | ストリーム / 乱数ストリーム | capacity *flow* is フロー |
| link / weak link | リンク / 弱点 | the feature is 弱点 |
| importance measures | 重要度指標 | Vesely–Fussell and Birnbaum stay Latin |
| armed (event state) | 準備完了 | standby-ready; distinct from 待機 (standby) |

The engine writes state values (`Running`, `Repairing`, `Idle`, `Done`)
and the `Start`/`End` marker names into results, FEV and data-table cells
verbatim; those cells are not translated. Where the GUI uses the same
words as labels (the Inspector's node kind, the state legend) the
catalogue translates them. The File button's key tip is still `F`, so the
Japanese tooltip says *Alt、次に F* even though the English source says
*then E*. Acronyms such as MTBDE, MDT, MTTF, RBD, BDD, FEV and AWB are
never transliterated. Japanese has no grammatical plural, so singular and
plural sources use the same translation.

Known untranslated strings outside the catalogue: status messages built
from f-strings keep their English fixed parts (see *Remaining gaps*).
