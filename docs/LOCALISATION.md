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
   their named context (`Command search`, `Phase`, `Progress`, ...). Use a
   context of its own where one English word is two words elsewhere: *Cut*
   the clipboard command and *Cut* the phase state, for example.
3. **Sentences built at run time** — f-strings and joined literals, in the
   GUI and in the parts of `raptor/api` whose text the GUI shows (Advisor
   findings, validation messages, metric descriptions).
   `tools/locale_extract.py` turns each into a template with numbered
   places: `f"{n} runs of {m}"` becomes `%1 runs of %2`. The list is written
   to `raptor/gui/locale/templates.json`, which ships with the application;
   `i18n.translate_source()` matches a finished sentence against it, longest
   fixed text first, and fills the translation with the same values.

Only text the GUI can show is scanned. The documentation book and the MCP server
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

Text set after that pass (a label rewritten when a run finishes) is
translated as it is set: once a language is installed, `i18n` wraps
`setText`, `setToolTip` and the like for widgets in a translated window.

Text a widget paints itself (`QPainter.drawText` in a chart, a drivers bar)
is never seen by either pass: translate it where it is drawn, with
`i18n.tr` or `i18n.translate_source`.

`i18n.install` also names a Japanese or Simplified Chinese font behind the
interface's own. Without it the system may choose a Traditional Chinese one,
which draws the full stop and comma in the middle of the line.

Status messages go through `i18n.TranslatingStatusBar`. A message made of
several sentences or lines is translated only if every one of them is in the
catalogue; otherwise it is left in English rather than shown in a mixture.

Codes in `i18n.TEMPLATES` say how a value in a sentence is treated: as it is
(the default), as a unit, as a word that must itself be translated, or as a
number. Add an entry there only when the default is wrong.

## What is translated now

- **German (`de`)**, **Spanish (`es`)**, **Brazilian Portuguese
  (`pt_BR`)**, **Simplified Chinese (`zh_CN`)** and **Japanese (`ja`)** ship
  the full GUI catalogue: ribbon, File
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
- A regional setting uses the catalogue of its language: `de_AT` → `de`,
  `es_MX` → `es`, `pt_PT` → `pt_BR`, `zh_TW` → `zh_CN`. Anything else is
  English.
- Preference: **Appearance ▸ Language**, `System language` or a shipped
  catalogue. A change applies on the next launch; the label includes the
  translated/total count whenever a catalogue is partial, so partial work
  is never presented as complete.
- Qt's own standard buttons and file dialogs follow the language too
  (`qtbase_<code>.qm`), and the installer bundles all the catalogues.
- The settings key is `appearance/language`; the CLI writes the same
  QSettings file as the GUI:

  ```sh
  raptor config set appearance/language de      # or es, ja, pt_BR, zh_CN
  ```

- Source catalogues: `raptor/gui/locale/raptor_<code>.ts`; compiled:
  `raptor_<code>.qm`. Coverage is reported by
  `python tools/gen_locale_catalogue.py raptor/gui/locale/raptor_de.ts --coverage`
  (add `--missing` to list what is untranslated) and by
  `raptor.gui.i18n.coverage_report()`. A plural entry counts only when every
  form is filled in.

## Adding or updating a language

Generate the catalogue (the generator keeps existing translations, adds
unfinished entries for new strings, and seeds them from
`tools/locale_<code>.json`):

```sh
for code in de es ja pt_BR zh_CN; do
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

- **No native-speaker or engineering review has been done** on the German
  and Spanish catalogues, nor on the revised Portuguese, Chinese and
  Japanese ones. Treat the glossaries below as proposals until one has.
- A sentence no template matches stays English: a new f-string built in a
  way the extractor cannot follow, or one split across variables. Run the
  GUI in the language to find them.
- Values the engine writes into tables (event-log states and descriptions,
  `Start`/`End`), the units in Project Settings, and expression keywords stay English by design. So do model
  data and command-line, API and MCP names.
- Dynamic data displayed in a label that exactly matches a UI source string
  can be translated by the tree pass (for example a block named "Model");
  this is rare and harmless, but it is why the pass only runs once per
  window.
- Documentation, including the Keyboard Shortcuts window that shows a page
  of it, and MCP strings remain English by design.
- Do not machine-translate engineering terms without a reviewer: `MTBDE`,
  `spares`, `repair hold` and `duty cycle` have precise meanings in this
  domain. The `pt_BR` glossary uses *sobressalentes* for spares,
  *ciclo de trabalho* for duty cycle, and keeps acronyms such as MTBDE,
  BDD and RBD unchanged. The `zh_CN` glossary uses 备件, 工作系数 and keeps
  the same acronyms in Latin script. The `ja` glossary uses 予備品,
  負荷率, ディペンダビリティ and the same Latin acronyms.

## Questions for a native reviewer

An AI review of every string raised these. Each is a choice between terms in
use, so a reliability engineer who works in the language should settle it.
Changing one means changing it throughout the catalogue.

| Language | English | Now | Alternative |
| --- | --- | --- | --- |
| es | dependability | confiabilidad | means *reliability* in Latin America |
| es | down / crew | inactivo / equipo | indisponible / cuadrilla |
| de | down, downtime | ausgefallen (in places), Ausfallzeit | nicht funktionsfähig, Nichtverfügbarkeitszeit |
| de | trial | Versuch | Replikation |
| pt_BR | trial | ensaio | replicação (*ensaio* is a physical test) |
| pt_BR | downtime / standby | inatividade / em espera | indisponibilidade / reserva |
| zh_CN | availability, reliability as a number | 可用性, 可靠性 | 可用度, 可靠度 |
| zh_CN | standby / hazard rate | 待机 / 失效率 | 备用 / 风险率 |
| ja | reliability as a number | 信頼性 | 信頼度 (JIS Z 8115) |
| ja | availability | 可用性 | アベイラビリティ |
| all | number format | 1,385.5 | the language's own separators |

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
| failure / repair | falha / reparo | the FEV command is *Reparar*; the element state is *Em reparo* |
| spare / sparing / spare pool | sobressalente / provisão de sobressalentes / pool de sobressalentes | *pool* is kept as the usual industry loanword |
| downtime | inatividade | *tempo de inatividade* where the duration needs saying; the *down times* data file lists *instantes de inatividade* |
| dependability | dependabilidade | ABNT NBR 5462 term; distinct from *confiabilidade* (reliability) |
| PM | MP | *manutenção preventiva*; the acronym is kept |
| availability / target | disponibilidade / meta | |
| duty cycle | ciclo de trabalho | *rated duty* is *regime nominal* |
| canvas | diagrama | *tela* only for the screen (*na tela*, *tela cheia*) |
| model / template | modelo / modelo | ambiguous in English too; *modelo de bloco* and *modelos da biblioteca* disambiguate |
| stream (random) | fluxo | capacity *flow* is also *fluxo*; prefer *fluxo aleatório* when space allows |

Engine state names (`Running`, `Repairing`, `Idle`, `Done`) stay English in
the event log, which shows the engine's own words; the interface around it
translates them. Ribbon key tips are fixed letters in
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
| cut / linked / armed / done | 切断 / 直连 / 已就绪 / 已耗尽 | element states |
| component / part | 部件 / 零件 | |
| reorder level | 再订货点 | |
| emergency / routine order | 紧急 / 定期 | |
| standard error | 标准误 | |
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
| cut / linked | カット / 直結 | element states |
| cold / warm standby | コールドスタンバイ / ウォームスタンバイ | |
| antithetic / voting | 対称変量 / 多数決冗長 | |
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

## de glossary and reviewer notes

`tools/locale_de.json` is the translation memory. Commands are infinitives,
explanations address the reader as *Sie*, and quotation marks are „…“.

| English | de | Note |
| --- | --- | --- |
| block / node / event / hierarchy | Block / Knoten / Ereignis / Hierarchie | fixed domain nouns |
| run (noun) / to run | Lauf / ausführen | |
| trial | Versuch | Monte Carlo replication |
| failure / repair | Ausfall / Reparatur | |
| spare / sparing / spare pool | Ersatzteil / Ersatzteilversorgung / Ersatzteilpool | |
| downtime / outage | Ausfallzeit / Stillstand | duration, and the event |
| hold | Wartezeit | repair, PM and logistics holds |
| reliability / availability / dependability | Zuverlässigkeit / Verfügbarkeit / Verlässlichkeit | |
| PM | vorbeugende Instandhaltung (PM) | the acronym is kept |
| link (diagram) / link (rate, part) | Verbindung / Verknüpfung | |
| weak link | Schwachstelle | |
| canvas | Zeichenfläche | |
| cut / linked / armed / done | Getrennt / Verbunden / Bereit / Verbraucht | element states |
| finding | Befund | Advisor |
| down (state) | nicht funktionsfähig | not *ausgefallen* where PM, idle or a hold is included |
| random stream | Zufallsstrom | never *Strom* alone |
| duty cycle | Einschaltdauer | |
| sweep / run length | Parametervariation / Lauflänge | |

## es glossary and reviewer notes

`tools/locale_es.json` is the translation memory. It uses neutral
international Spanish, *usted*, and «…» for quotation marks.

| English | es | Note |
| --- | --- | --- |
| block / node / event / hierarchy | bloque / nodo / evento / jerarquía | fixed domain nouns |
| run (noun) / to run | ejecución / ejecutar | |
| trial | ensayo | Monte Carlo replication |
| failure / repair | fallo / reparación | *falla* is usual in much of Latin America |
| spare / spare pool | repuesto / reserva de repuestos | |
| downtime / outage | inactividad / parada | duration, and the event |
| hold | espera | repair, PM and logistics holds |
| reliability / availability / dependability | fiabilidad / disponibilidad / confiabilidad | *confiabilidad* means reliability in Latin America: a reviewer should confirm |
| PM | mantenimiento preventivo (MP) | |
| link (diagram) / link (rate, part) | enlace / vínculo | |
| weak link | eslabón débil | |
| canvas | lienzo | |
| cut / linked / armed / done | Cortado / Puenteado / Armado / Agotado | element states |
| finding | hallazgo | Advisor |
