"""The ribbon's commands and layout, as data.

`COMMANDS` says what every plain command is (text, tooltip, shortcut,
handler, icon, when it is available). `LAYOUT` says which page, group and
position it sits in, and names the builder for each composite control that
is more than a button (`ribbon_builders.py`). `commands.py` turns both into
the live ribbon.

Adding a command is a `CommandSpec` here plus a `Btn` in `LAYOUT`; moving
one is editing `LAYOUT`. Nothing here imports Qt widgets or `MainWindow`, so
`test_command_table.py` can check the whole table without building a window.

Availability: `enabled_when` names a rule in `commands.PREDICATES` --
"model_open", "has_file", "can_simulate" (valid model, nothing running),
"run_active", "background_run". `CommandRegistry.refresh` applies them all
from one `AppState`, which `MainWindow._command_state` derives from live
objects, so it is safe to call at any time. That replaced ~30 scattered
`setEnabled` calls (each run start and end, a timer, the load path) that
disagreed with each other -- and ~50 lines in `_load_into_app` that left 37
commands enabled after File > Close. Commands that follow something else (a
selection, the analysis lock) still carry `enabled=False/True` and are
driven by their own code.
"""
from __future__ import annotations

from raptor.gui.commands import Btn, CommandSpec, Custom, Group, Page
from raptor.gui.ui import help_targets

COMMANDS: tuple[CommandSpec, ...] = (
    # ---- File --------------------------------------------------------
    CommandSpec(
        id="file.open",
        attr="_open_action",
        text="Open",
        icon="folder_open_icon:text",
        tooltip="Open an .rbd or .rbds file (Ctrl+O)",
        handler="_open_file",
        shortcut="Ctrl+O",
        enabled_when="not_running"),
    CommandSpec(
        id="file.save",
        attr="_save_action",
        text="Save",
        icon="save_icon:text",
        tooltip="Save (Ctrl+S)",
        handler="_save_file",
        shortcut="Ctrl+S",
        # Any open model: a never-saved one asks where (Save As). It used
        # to need a file on disk, so Ctrl+S on a new model or an example
        # silently did nothing.
        enabled_when="model_open"),
    CommandSpec(
        id="file.save_as",
        attr="_save_as_action",
        text="Save As",
        icon="save_as_icon:text",
        tooltip=("Save to a new .rbds, .rbdz (model + saved results) or "
                 ".rbd file (Ctrl+Shift+S)"),
        handler="_save_file_as",
        shortcut="Ctrl+Shift+S",
        enabled_when="model_open"),
    CommandSpec(
        id="file.copy_path",
        attr="_copy_path_action",
        text="Copy File Path",
        icon="copy_path_icon:text",
        tooltip="Copy this model's full file path to the clipboard",
        handler="_copy_current_file_path",
        enabled_when="has_file"),
    CommandSpec(
        id="file.copy_folder",
        attr="_copy_folder_action",
        text="Copy Folder Path",
        icon="copy_folder_icon:text",
        tooltip="Copy the folder this model is saved in to the clipboard",
        handler="_copy_current_folder_path",
        enabled_when="has_file"),
    CommandSpec(
        id="file.import_awb",
        attr="_import_awb_action",
        text="Import Availability Workbench…",
        icon="awb_import_icon:text",
        tooltip=(
            "Open an Isograph Availability Workbench 5.0 .awb project as a "
            "new RAPTOR model; the summary lists what AWB features RAPTOR "
            "cannot represent"),
        handler="_import_awb",
        enabled_when="not_running"),
    CommandSpec(
        id="file.new",
        attr="_new_action",
        text="New",
        icon="new_file_icon:text",
        tooltip="Create a new blank model (Ctrl+N)",
        handler="_new_file",
        shortcut="Ctrl+N",
        enabled_when="not_running"),
    CommandSpec(
        id="file.history",
        attr="_history_action",
        text="Version History…",
        icon="history_clock_icon:text",
        tooltip=(
            "Browse the versions you saved with Save Version Now; open one "
            "as a copy or restore it to the file"),
        handler="_open_history_dialog",
        enabled_when="has_file"),
    CommandSpec(
        id="file.remove_results",
        attr="_remove_results_action",
        text="Remove Results from File…",
        icon="remove_results_icon:text",
        tooltip=("Delete the results saved in this file; the model and the "
                 "results on screen are not changed. An old .rbds that "
                 "still holds earlier results is cleaned the same way."),
        handler="_remove_results_from_file",
        enabled_when="file_has_results"),
    CommandSpec(
        id="file.save_version",
        attr="_save_version_action",
        text="Save Version Now…",
        icon="save_version_icon:text",
        tooltip=(
            "Save the current state as a named version inside this file"),
        handler="_save_version_now",
        enabled_when="can_save_version"),
    CommandSpec(
        id="file.close_file",
        shortcut="Ctrl+W",
        attr="_close_file_action",
        text="Close",
        icon="close_file_icon:text",
        tooltip=("Close the current model (with save prompt); with other "
                 "models open, close this window and switch to another"),
        handler="_close_current_file",
        enabled_when="can_close"),
    CommandSpec(
        id="file.quit",
        attr="_quit_action",
        text="Quit",
        icon="close_x_icon:text",
        tooltip="Quit RAPTOR Studio (Ctrl+Q)",
        handler="_quit_all",
        shortcut="Ctrl+Q"),
    CommandSpec(
        id="file.print",
        attr="_print_action",
        text="Print…",
        icon="printer_icon:text",
        tooltip=(
            "Print diagrams, simulation results and the Weak Link analysis with a"
            " project title block (Ctrl+P)"),
        handler="_open_print_dialog",
        shortcut="Ctrl+P",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export",
        attr="_export_action",
        text="Export\u2026",
        icon="export_icon:text",
        tooltip=(
            "Save the report, the tables or the diagram: one window, pick the "
            "file type (PDF, Excel, OpenDocument, SVG or PNG)"),
        handler="_export_any",
        shortcut="Ctrl+E",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_pdf",
        attr="_export_pdf_action",
        text="Export PDF…",
        icon="pdf_icon:text",
        tooltip=(
            "Save the printable report (diagram + results + weak link) as a PDF "
            "file"),
        handler="_export_pdf",
        enabled_when="model_open"),
    CommandSpec(
        id="file.share_safe",
        attr="_share_safe_action",
        text="Share-safe Copy…",
        icon="share_safe_icon:text",
        tooltip=(
            "Write a copy with element names, comments and chosen "
            "annotations removed; IDs, links and data are kept"),
        handler="_share_safe_copy",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_awb",
        attr="_export_awb_action",
        text="Export to Availability Workbench…",
        icon="awb_export_icon:text",
        tooltip=(
            "Save this model as an Isograph Availability Workbench 5.0 .awb "
            "project; the summary lists what RAPTOR features AWB cannot "
            "represent"),
        handler="_export_awb",
        enabled_when="model_open"),
    CommandSpec(
        id="file.preview_awb",
        attr="_preview_awb_action",
        text="Check Availability Workbench Export…",
        icon="awb_preview_icon:text",
        tooltip=(
            "Report what an Availability Workbench export would substitute, "
            "partially map or drop, without writing a file"),
        handler="_preview_awb",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_awb_normalized",
        attr="_export_awb_normalized_action",
        text="Export Reduced AWB Model…",
        icon="awb_normalize_icon:text",
        tooltip=(
            "Save a matched pair: a reduced RAPTOR model and the .awb it "
            "represents, for a fair engine-to-engine comparison"),
        handler="_export_awb_normalized",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_tables",
        attr="_export_tables_action",
        text="Export Tables\u2026",
        icon="export_tables_icon:text",
        tooltip=(
            "Choose which tables to write, the model's and a run's results, "
            "as CSV files, text or one spreadsheet with a tab per table"),
        handler="_export_tables",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_xlsx",
        attr="_export_xlsx_action",
        text="Export Excel Workbook\u2026",
        icon="export_xlsx_icon:text",
        tooltip=(
            "Save the model's tables and the latest run's results as one "
            "Excel workbook (.xlsx), set up to read, filter and print"),
        handler="_export_workbook_xlsx",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_ods",
        attr="_export_ods_action",
        text="Export OpenDocument Spreadsheet\u2026",
        icon="export_ods_icon:text",
        tooltip=(
            "Save the model's tables and the latest run's results as one "
            "OpenDocument spreadsheet (.ods) for LibreOffice and other "
            "OpenDocument applications"),
        handler="_export_workbook_ods",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_svg",
        attr="_export_svg_action",
        text="Export Diagram SVG…",
        icon="svg_icon:text",
        tooltip=(
            "Save the currently displayed hierarchy level as a scalable vector "
            "(.svg) file, for editing or embedding elsewhere at any resolution"),
        handler="_export_diagram_svg",
        enabled_when="model_open"),
    CommandSpec(
        id="file.export_png",
        attr="_export_png_action",
        text="Save Bitmap",
        icon="image_icon:text",
        tooltip="Save the diagram view as a PNG image",
        handler="_export_bitmap",
        enabled_when="model_open"),
    CommandSpec(
        id="file.copy_view",
        attr="_copy_view_action",
        text="Copy View",
        icon="copy_view_icon:text",
        tooltip="Copy the current view to the clipboard as a high-resolution PNG",
        handler="_copy_view_to_clipboard",
        enabled_when="model_open"),
    # ---- Home --------------------------------------------------------
    CommandSpec(
        id="home.select_all",
        on_canvas=True,
        attr="_select_all_action",
        text="Select All",
        icon="select_all_icon:accent",
        tooltip="Select all blocks/nodes/events/hierarchies (Ctrl+A)",
        handler="_select_all",
        shortcut="Ctrl+A",
        enabled_when="model_open"),
    CommandSpec(
        id="home.copy",
        attr="_copy_action",
        text="Copy",
        icon="copy_icon:text",
        tooltip="Copy the selected elements",
        handler="_edit_copy",
        enabled_when="can_copy"),
    CommandSpec(
        id="home.cut",
        attr="_cut_action",
        text="Cut",
        icon="cut_icon:text",
        tooltip="Copy and delete the selected elements",
        handler="_edit_cut",
        enabled_when="can_copy"),
    CommandSpec(
        id="home.paste",
        attr="_paste_action",
        text="Paste",
        icon="paste_icon:text",
        tooltip="Paste previously copied elements with fresh ids",
        handler="_edit_paste",
        enabled_when="can_paste"),
    CommandSpec(
        id="view.focus",
        attr="_focus_action",
        text="Focus",
        icon="focus_icon:text",
        tooltip="Dim everything except the selection (topology stays)",
        handler="_diagram_dock.view.set_focus_mode",
        on="toggled",
        checkable=True),
    CommandSpec(
        id="view.tag_colours",
        attr="_tag_colours_action",
        text="Tag Colours",
        icon="tag_colours_icon:text",
        tooltip=("Colour by tag: a stripe above each tagged element, one "
                 "colour per tag (up to three). View only; shows beside any "
                 "result overlay. The Tags panel sets the colours"),
        handler="_set_tag_colours",
        on="toggled",
        enabled_when="model_open",
        checkable=True),
    CommandSpec(
        id="view.state_legend",
        attr="_state_legend_action",
        text="State Legend",
        icon="state_legend_icon:text",
        tooltip=("Show or hide the state colour legend along the bottom edge "
                 "of the canvas, starting at the left, while a Debug "
                 "session, an animated run, or Failure Effects View colours "
                 "the elements. When the legend would reach the minimap, the "
                 "minimap moves up to stay clear of it."),
        handler="_set_state_legend_shown",
        on="toggled",
        checkable=True,
        checked=True),
    CommandSpec(
        id="view.show_annotations",
        attr="_show_annotations_action",
        text="Annotations",
        icon="show_annotations_icon:text",
        tooltip="Show or hide every annotation (text, shapes, arrows) on "
                "the canvas. Hidden annotations stay in the model and are "
                "saved.",
        handler="_set_annotations_shown",
        on="toggled",
        checkable=True,
        checked=True),
    CommandSpec(
        id="view.show_comment_notes",
        attr="_show_comment_notes_action",
        text="Comments",
        icon="comment_notes_icon:text",
        tooltip="Show or hide only the canvas notes that show an "
                "element's comment; other annotations stay.",
        handler="_set_comment_notes_shown",
        on="toggled",
        checkable=True,
        checked=True),
    CommandSpec(
        id="model.quick_add",
        attr="_quick_add_action",
        text="Quick Add",
        icon="quick_add_icon:accent",
        tooltip="Repeat the selected block in series or parallel, or add a "
                "copy or a part type (Space or / on the canvas)",
        handler="_diagram_dock.view.show_quick_add",
        enabled_when="model_open"),
    CommandSpec(
        id="view.command_search",
        attr="_command_search_action",
        text="Run a Command…",
        icon="command_search_icon:text",
        tooltip="Search every command by name (Ctrl+Shift+P)",
        handler="_command_search",
        shortcut="Ctrl+Shift+P",
        more_shortcuts=("Ctrl+K",)),
    CommandSpec(
        id="data.find_replace",
        attr="_find_replace_action",
        text="Find and Replace…",
        icon="find_replace_icon:text",
        tooltip="Find and replace in the Data Tables grid (Ctrl+H there)",
        handler="_data_tables_find_replace"),
    CommandSpec(
        id="home.duplicate",
        on_canvas=True,
        attr="_duplicate_action",
        text="Duplicate",
        icon="duplicate_icon:accent",
        tooltip="Duplicate the selected elements in place (Ctrl+D)",
        handler="_edit_duplicate",
        shortcut="Ctrl+D",
        enabled_when="can_duplicate"),
    CommandSpec(
        id="home.duplicate_parallel",
        on_canvas=True,
        attr="_duplicate_parallel_action",
        text="Duplicate in Parallel",
        icon="duplicate_parallel_icon:text",
        tooltip="Copy the selected block in parallel between its "
                "neighbours (Ctrl+Alt+D)",
        handler="_edit_duplicate_parallel",
        shortcut="Ctrl+Alt+D",
        enabled_when="can_duplicate"),
    CommandSpec(
        id="home.array",
        attr="_array_action",
        text="Array…",
        icon="array_icon:text",
        tooltip="Duplicate the selection in a row or column",
        handler="_edit_array",
        enabled_when="can_duplicate"),
    CommandSpec(
        id="home.paste_data",
        on_canvas=True,
        attr="_paste_data_action",
        text="Paste Special…",
        icon="paste_data_icon:text",
        tooltip="Copy chosen parts of the copied element (failure, repair, "
                "spares, PM, costs, tags, comment...) onto the selected "
                "elements (Ctrl+Shift+V)",
        handler="_edit_paste_data",
        shortcut="Ctrl+Shift+V",
        enabled_when="can_copy"),
    CommandSpec(
        id="home.syscfg",
        attr="_syscfg_action",
        text="Project Settings",
        icon="model_info_icon:text",
        tooltip="Project Settings — simulation-wide configuration for this model",
        handler="_open_project_settings",
        enabled_when="model_open"),
    CommandSpec(
        id="home.health",
        attr="_health_action",
        text="Project Health",
        icon="health_icon:text",
        tooltip=(
            "Project statistics and housekeeping issues: unnamed elements, "
            "duplicate names, unused pools and validation findings"),
        handler="_open_project_health",
        enabled_when="model_open"),
    CommandSpec(
        id="home.validate",
        attr="_validate_action",
        text="Issues",
        icon="check_badge_icon:go",
        tooltip=(
            "What stops the model running, and warnings that do not: a "
            "tick when it can run, a red cross when it cannot (F7)"),
        handler="_validate_model",
        kwargs=(("quiet", False),),
        shortcut="F7",
        enabled_when="model_open"),
    CommandSpec(
        id="data.own_streams",
        attr="_own_streams_action",
        text="Separate Streams",
        icon="streams_icon:accent",
        tooltip=(
            "Give every block that shares a random stream a failure and "
            "repair stream of its own, saved in the model, so a change to "
            "one block does not shift the others' draws. In a model with "
            "hierarchies, tick In all hierarchies to do every level at "
            "once. Blocks after the 49th use the common stream. Results change, "
            "and Raptor 7 gives the same new ones from the saved model. To try it without editing the "
            "model, use the Run panel's Streams option. Undoable"),
        handler="_give_blocks_own_streams",
        enabled_when="model_open"),
    # ---- Model -------------------------------------------------------
    CommandSpec(
        id="model.import_rbd",
        attr="_import_rbd_action",
        text="Import RBD",
        icon="import_rbd_icon:text",
        tooltip=(
            "Merge an existing model file in as one hierarchy: its Start/End "
            "markers become the new level's In/Out"),
        handler="_import_rbd",
        enabled_when="model_open"),
    CommandSpec(
        id="model.select",
        on_canvas=True,
        attr="_select_action",
        text="Select",
        icon="mouse_arrow_icon:accent",
        tooltip="Select tool (Q, Ctrl+1)",
        handler="_set_tool",
        args=("select",),
        on="toggled",
        shortcut="Q",
        more_shortcuts=("Ctrl+1",),
        checkable=True,
        checked=True,),
    CommandSpec(
        id="model.auto_layout",
        on_canvas=True,
        attr="_auto_layout_action",
        text="Auto Layout",
        icon="autolayout_icon:accent",
        tooltip=(
            "Rearrange the current hierarchy by graph flow. Direction and "
            "column wrap are in the Layout group. (Ctrl+L)"),
        handler="_auto_layout",
        shortcut="Ctrl+L",
        enabled_when="model_open"),
    CommandSpec(
        id="model.hier_up",
        attr="_hier_up_action",
        text="Up",
        icon="up_filled_icon:accent",
        tooltip="Ascend one hierarchy level (or double-click an Out marker)",
        handler="_diagram_dock.view.go_up",
        enabled=False),
    CommandSpec(
        id="model.hier_home",
        attr="_hier_home_action",
        text="Home",
        icon="home_icon:accent",
        tooltip="Return to the home level",
        handler="_diagram_dock.view.go_home",
        enabled=False),
    CommandSpec(
        id="model.collapse",
        on_canvas=True,
        shortcut="Ctrl+G",
        attr="_collapse_action",
        text="Collapse Selection",
        icon="collapse_icon:accent",
        tooltip=(
            "Move the selected elements into a NEW hierarchy; boundary links are "
            "rewired to the hierarchy oval"),
        handler="_on_collapse_selection",
        enabled_when="can_collapse"),
    CommandSpec(
        id="model.delete",
        on_canvas=True,
        attr="_delete_tool",
        text="Delete Selected",
        icon="delete_icon:text",
        tooltip="Delete selected blocks/nodes (Del)",
        handler="_diagram_dock.view.delete_selected",
        shortcut="Del",
        enabled_when="has_deletable"),
    CommandSpec(
        id="model.add_block",
        on_canvas=True,
        shortcut="Ctrl+2",
        attr="_add_block_tool",
        text="Add Block",
        icon="block_icon:accent",
        tooltip=("Click the canvas to place a new block. Click a link to "
                 "insert it in series, or a block, event or hierarchy to "
                 "add it in parallel"),
        handler="_set_tool",
        args=("add_block",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="model.add_node",
        on_canvas=True,
        shortcut="Ctrl+3",
        attr="_add_node_tool",
        text="Add Node",
        icon="node_icon:accent",
        tooltip=("Click the canvas to place a new Regular node, or click a "
                 "link to insert it in series"),
        handler="_set_tool",
        args=("add_node",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="model.add_event",
        on_canvas=True,
        shortcut="Ctrl+4",
        attr="_add_event_tool",
        text="Add Event",
        icon="event_icon:accent",
        tooltip=(
            "Click the canvas to place a new Bernoulli event (P=0.5 — edit it in "
            "the Inspector or Data Tables). Click a link to insert it in "
            "series, or a block, event or hierarchy to add it in parallel"),
        handler="_set_tool",
        args=("add_event",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="model.add_hier",
        on_canvas=True,
        shortcut="Ctrl+5",
        attr="_add_hier_tool",
        text="Add Hierarchy",
        icon="hierarchy_icon:accent",
        tooltip=("Click the canvas to place a new hierarchy (with its In/Out "
                 "markers). Click a link to insert it in series, or a block, "
                 "event or hierarchy to add it in parallel"),
        handler="_set_tool",
        args=("add_hierarchy",),
        on="toggled",
        checkable=True,
        enabled_when="can_add_hierarchy"),
    CommandSpec(
        id="model.connect",
        on_canvas=True,
        shortcut="Ctrl+6",
        attr="_connect_tool",
        text="Connect",
        icon="connect_icon:accent",
        tooltip="Click the source element, then the target",
        handler="_set_tool",
        args=("connect",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    # ---- Arrange -----------------------------------------------------
    CommandSpec(
        id="arrange.fit",
        attr="_fit_action",
        text="Fit",
        icon="fit_frame_icon:accent",
        tooltip="Fit all: fit the whole diagram to the window (Ctrl+0)",
        handler="_fit_all",
        shortcut="Ctrl+0",
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.zoom_percent",
        attr="_zoom_percent_action",
        text="Zoom %",
        icon="percent_zoom_icon:accent",
        tooltip="Zoom percent: set an exact zoom percentage",
        handler="_show_zoom_percent",
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.actual_size",
        attr="_actual_size_action",
        text="Actual Size (100%)",
        icon="actual_size_icon:accent",
        tooltip="Actual size: draw the model at 100% zoom",
        handler="_set_zoom_to",
        args=(100,),
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.zoom_in",
        attr="_zoom_in_action",
        text="Zoom In",
        icon="zoom_in_icon:accent",
        tooltip="Zoom into the diagram (Ctrl+= or Ctrl+wheel)",
        handler="_diagram_dock.view.zoom_by",
        args=(1.25,),
        shortcut="Ctrl+=",),
    CommandSpec(
        id="arrange.zoom_out",
        attr="_zoom_out_action",
        text="Zoom Out",
        icon="zoom_out_icon:accent",
        tooltip="Zoom out of the diagram (Ctrl+- or Ctrl+wheel)",
        handler="_diagram_dock.view.zoom_by",
        args=(0.8,),
        shortcut="Ctrl+-",),
    CommandSpec(
        id="arrange.zoom_selection",
        on_canvas=True,
        attr="_zoom_selection_action",
        text="Selection",
        icon="zoom_selection_icon:accent",
        tooltip=("Zoom to selection: fit the selected elements in the window"
                 " (Ctrl+Shift+0)"),
        handler="_zoom_to_selection",
        shortcut="Ctrl+Shift+0",
        enabled_when="has_movable_selection"),
    CommandSpec(
        id="arrange.zoom_hierarchy",
        attr="_zoom_hierarchy_action",
        text="Hierarchy",
        icon="zoom_hierarchy_icon:accent",
        tooltip=("Zoom to hierarchy: enter the selected hierarchy oval (like"
                 " double-clicking it)"),
        handler="_zoom_to_hierarchy",
        enabled_when="can_zoom_hierarchy"),
    CommandSpec(
        id="arrange.flip_h",
        attr="_flip_h_action",
        text="Flip Horizontal",
        icon="flip_h_icon:accent",
        tooltip=(
            "Mirror the selected items left-to-right about the middle of their"
            " span (select 2+). Shapes keep their size; only positions"
            " reflect."),
        handler="_diagram_dock.view.flip_selected",
        args=("h",),
        enabled_when="can_align"),
    CommandSpec(
        id="arrange.flip_v",
        attr="_flip_v_action",
        text="Flip Vertical",
        icon="flip_v_icon:accent",
        tooltip=(
            "Mirror the selected items top-to-bottom about the middle of their"
            " span (select 2+). Shapes keep their size; only positions"
            " reflect."),
        handler="_diagram_dock.view.flip_selected",
        args=("v",),
        enabled_when="can_align"),
    CommandSpec(
        id="arrange.anno_text",
        attr="_anno_text_tool",
        text="Text",
        icon="text_annotation_icon:accent",
        tooltip="Click to place a text annotation (double-click to edit)",
        handler="_set_tool",
        args=("anno_text",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.anno_rect",
        attr="_anno_rect_tool",
        text="Rectangle",
        icon="rect_annotation_icon:accent",
        tooltip="Drag a rectangle annotation",
        handler="_set_tool",
        args=("anno_rect",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.anno_ellipse",
        attr="_anno_ellipse_tool",
        text="Ellipse",
        icon="ellipse_annotation_icon:accent",
        tooltip="Drag an ellipse annotation",
        handler="_set_tool",
        args=("anno_ellipse",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.anno_arrow",
        attr="_anno_arrow_tool",
        text="Arrow",
        icon="arrow_annotation_icon:accent",
        tooltip="Click to place the tail, click again to place the head",
        handler="_set_tool",
        args=("anno_arrow",),
        on="toggled",
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.anno_image",
        attr="_anno_image_action",
        text="Image",
        icon="image_annotation_icon:accent",
        tooltip=(
            "Add a picture (PNG, JPEG, SVG, GIF, WebP, BMP or TIFF). You can also"
            " drop a file on the canvas or paste a picture"),
        handler="_diagram_dock.view.choose_image",
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.order_front",
        on_canvas=True,
        attr="_anno_order_front_action",
        text="Bring to Front",
        icon="bring_to_front_icon:accent",
        tooltip="Place the selected annotations in front of every diagram element (Ctrl+Shift+])",
        handler="_on_annotation_order",
        args=("front",),
        shortcut="Ctrl+Shift+]",
        # Follows the annotation selection (`_on_selection_changed`).
        enabled=False),
    CommandSpec(
        id="arrange.order_forward",
        on_canvas=True,
        attr="_anno_order_forward_action",
        text="Bring Forward",
        icon="bring_forward_icon:accent",
        tooltip="Move the selected annotations one step up the stack (Ctrl+])",
        handler="_on_annotation_order",
        args=("forward",),
        shortcut="Ctrl+]",
        # Follows the annotation selection (`_on_selection_changed`).
        enabled=False),
    CommandSpec(
        id="arrange.order_backward",
        on_canvas=True,
        attr="_anno_order_backward_action",
        text="Send Backward",
        icon="send_backward_icon:accent",
        tooltip="Move the selected annotations one step down the stack (Ctrl+[)",
        handler="_on_annotation_order",
        args=("backward",),
        shortcut="Ctrl+[",
        # Follows the annotation selection (`_on_selection_changed`).
        enabled=False),
    CommandSpec(
        id="arrange.order_back",
        on_canvas=True,
        attr="_anno_order_back_action",
        text="Send to Back",
        icon="send_to_back_icon:accent",
        tooltip="Place the selected annotations behind every diagram element (links and hierarchy ovals included) (Ctrl+Shift+[)",
        handler="_on_annotation_order",
        args=("back",),
        shortcut="Ctrl+Shift+[",
        # Follows the annotation selection (`_on_selection_changed`).
        enabled=False),
    # ---- Data --------------------------------------------------------
    CommandSpec(
        id="data.export_library",
        attr="_export_library_action",
        text="Export Library",
        icon="export_lib_icon:text",
        tooltip="Save every block of this model as reusable templates",
        handler="_export_block_library",
        enabled_when="model_open"),
    CommandSpec(
        id="data.import_library",
        attr="_import_library_action",
        text="Import Library",
        icon="import_lib_icon:text",
        tooltip=(
            "Add a block template from a library file, or update same-named "
            "blocks' failure/repair data"),
        handler="_import_block_library",
        enabled_when="model_open"),
    CommandSpec(
        id="data.block_defaults",
        attr="_block_defaults_action",
        text="Block Defaults…",
        icon="form_defaults_icon:text",
        tooltip=("Set the failure and repair distributions and sparing a NEW "
                 "block starts with"),
        handler="_edit_block_defaults",
        enabled_when="model_open"),
    CommandSpec(
        id="data.mass_edit",
        attr="_mass_edit_action",
        text="Mass Edit…",
        icon="pencil_multi_icon:text",
        tooltip=(
            "Apply a failure/repair distribution to all selected elements at once"
            " (select 2+ elements)"),
        handler="_on_mass_edit",
        enabled_when="can_mass_edit"),
    CommandSpec(
        id="data.tags",
        attr="_tags_action",
        text="Tags…",
        icon="tag_icon:text",
        tooltip=(
            "Component tags — coloured labels on elements that may span "
            "hierarchies. Opens the Tags panel beside the canvas; filter "
            "the Explorer or a chart by one. They never change the "
            "simulation"),
        handler="_show_tags_dock",
        enabled_when="model_open"),
    CommandSpec(
        id="data.import_table",
        attr="_import_table_action",
        text="Import Table…",
        icon="csv_icon:text",
        tooltip=(
            "Import failure/repair parameters, PM settings or stock from "
            "an Excel (.xlsx) or OpenDocument (.ods) sheet. Values are "
            "validated first and applied as one undo step; formula cells "
            "use the workbook's calculated value"),
        handler="_import_data_table",
        enabled_when="model_open"),
    CommandSpec(
        id="data.import_template",
        attr="_import_template_action",
        text="Data Table Template…",
        icon="table_template_icon:text",
        tooltip=(
            "Save the open model's block data as an Excel (.xlsx) or "
            "OpenDocument (.ods) sheet with the columns Import Table reads. "
            "Edit it, then import it back"),
        handler="_export_import_template",
        enabled_when="model_open"),
    CommandSpec(
        id="data.phases",
        attr="_phases_action",
        text="Phases…",
        icon="phase_icon:text",
        tooltip=(
            "Phases — mission phase durations and per-element Active/Link/Cut "
            "assignment"),
        handler="_open_phasing_dialog",
        enabled_when="model_open"),
    # ---- Simulate ----------------------------------------------------
    CommandSpec(
        id="sim.run",
        attr="_run_action",
        text="Run",
        icon="play_icon:go",
        tooltip=(
            "Run the simulation (F5): at full speed on the cores shown "
            "beside it, or animated on one core when Animate is on"),
        handler="_on_run",
        shortcut="F5",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="sim.step",
        attr="_step_action",
        text="Step",
        icon="step_icon:accent",
        tooltip=(
            "Advance one scheduler entry (F6) — one batch of simultaneous "
            "events; watch states change"),
        handler="_on_step",
        shortcut="F6",
        enabled_when="can_simulate"),
    CommandSpec(
        id="sim.step_continue",
        attr="_step_continue_action",
        text="Continue",
        icon="continue_icon:go",
        tooltip=(
            "Continue until an enabled breakpoint fires (or the run ends). "
            "With Animate on, at the speed set in Simulate ▸ Speed; with it "
            "off, at full speed"),
        handler="_on_step_continue",
        enabled_when="can_continue_step"),
    CommandSpec(
        id="sim.step_next_time",
        attr="_step_next_time_action",
        text="Next Time",
        icon="next_time_icon:accent",
        tooltip=(
            "Go to the next moment of simulation time and finish everything "
            "due then, in one click (Shift+F6)"),
        handler="_on_step_next_time",
        shortcut="Shift+F6",
        enabled_when="can_simulate"),
    CommandSpec(
        id="sim.step_continue_all",
        attr="_step_continue_all_action",
        text="Continue Runs",
        icon="continue_runs_icon:go",
        tooltip=(
            "Continue across this run and every later run until an enabled "
            "breakpoint fires (or the last run ends), at the same speed as "
            "Continue. Continue stops at the end of this run"),
        handler="_on_step_continue_all",
        enabled_when="can_continue_step"),
    CommandSpec(
        id="sim.step_pause",
        attr="_step_pause_action",
        text="Pause",
        icon="step_pause_icon:text",
        tooltip=("Pause a running Continue, or an animated run, after the "
                 "current event (Esc)"),
        handler="_on_debug_pause",
        enabled_when="can_debug_pause"),
    CommandSpec(
        id="sim.step_finish",
        attr="_step_finish_action",
        text="Finish",
        icon="finish_flag_icon:go",
        tooltip=("Finish the stepped run and every remaining run of the "
                 "batch at full speed, then show the results as after a "
                 "normal run (F8). Breakpoints and logpoints are off from "
                 "here on: nothing stops the runs again"),
        handler="_on_step_finish",
        shortcut="F8",
        enabled_when="stepping"),
    CommandSpec(
        id="sim.run_to",
        attr="_run_to_action",
        text="Run to time…",
        icon="run_to_time_icon:accent",
        tooltip=(
            "Advance until the sim time set in Step Settings (Debug tab) is "
            "reached (or the run ends)"),
        handler="_on_run_to",
        enabled_when="can_simulate"),
    CommandSpec(
        id="sim.terminate",
        attr="_terminate_action",
        text="Terminate",
        icon="terminate_icon:stop",
        tooltip=(
            "Early Terminate: finalize the stepped run at the "
            "CURRENT sim time — partial results are kept (Shift+F5). "
            "During Continue it pauses first; during Finish it keeps the "
            "runs already done"),
        handler="_on_step_terminate",
        shortcut="Shift+F5",
        enabled_when="can_terminate"),
    CommandSpec(
        id="sim.restart_step",
        attr="_restart_step_action",
        text="Restart",
        icon="restart_icon:text",
        tooltip=(
            "Restart: discard this stepped run and begin a fresh one — all"
            " state reset to kickoff values (Ctrl+Shift+F5)"),
        handler="_on_step_restart",
        shortcut="Ctrl+Shift+F5",
        enabled_when="stepping"),
    CommandSpec(
        id="sim.run_settings",
        attr="_run_settings_action",
        text="Run Settings…",
        icon="sliders_icon:text",
        tooltip=(
            "Open the Run panel — the single editor for trials, "
            "termination, analyses and recording"),
        handler="_show_run_panel",
        enabled_when="run_settings_available"),
    CommandSpec(
        id="sim.precision",
        attr="_precision_action",
        text="Trials to Precision…",
        icon="precision_icon:accent",
        tooltip=(
            "How many trials the answer needs: runs a copy in growing batches "
            "until the confidence interval is within a stated precision (for "
            "availability, of the unavailability), then sets the trials for "
            "the next Run."),
        handler="_open_precision_dialog",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="sim.sweep",
        attr="_sweep_action",
        text="Sweep…",
        icon="sweep_icon:accent",
        tooltip=(
            "Run the model once per value of one number -- a failure or "
            "repair parameter, an expression, the k of a k-of-n node -- and see the "
            "results as a table and a chart. Choose the table's columns, "
            "then export just those as CSV or XLSX. Full speed, on the "
            "cores in the Cores box. Runs on copies: the open model is not "
            "changed."),
        handler="_open_sweep_dialog",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="sim.compare",
        attr="_compare_action",
        text="Compare…",
        icon="compare_icon:accent",
        tooltip=(
            "Run several models -- this one and others from disk -- with the "
            "same number of trials and compare their results, best in bold. "
            "Full speed, on the cores in the Cores box. Runs on copies: "
            "nothing is changed."),
        handler="_open_compare_dialog",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="sim.recommend",
        attr="_recommend_action",
        text="Recommend…",
        icon="recommend_icon:accent",
        tooltip=(
            "Find the blocks that cause the most downtime, propose one change "
            "for each (faster repair, one more spare, one more crew, ...) and "
            "test every change against this model with paired runs: the "
            "change, the gain it measurably gives and its cost. Runs on "
            "copies; Apply writes a change in as one undo step."),
        handler="_open_recommend_dialog",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="analyse.whatif",
        attr="_whatif_action",
        text="What If…",
        icon="whatif_icon:accent",
        tooltip=(
            "Compare changes with this model: half a block's repair time, one "
            "more spare, no PM, or any PATH=VALUE change. Base and each "
            "scenario run with the same seed, so the gain is measured pair by "
            "pair. Runs on copies; Apply writes a scenario in as one undo step."),
        handler="_open_whatif_dialog",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="analyse.sensitivity",
        attr="_sensitivity_action",
        text="Sensitivity…",
        icon="tornado_icon:accent",
        tooltip=(
            "Which inputs the result is most sensitive to: each block's life "
            "and repair, PM intervals, spare stock and crews moved low and "
            "high one at a time with paired runs, drawn as a tornado, widest "
            "swing first. Runs on copies."),
        handler="_open_sensitivity_dialog",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="analyse.optimise_spares",
        attr="_optimise_spares_action",
        text="Spares…",
        icon="spares_optimise_icon:accent",
        tooltip=(
            "The cheapest spare stock that meets an availability target with "
            "95 % confidence, or the whole cost/availability trade-off, found "
            "with paired runs. Runs on copies; Apply writes the stock in."),
        handler="_open_optimise_spares",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="analyse.optimise_pm",
        attr="_optimise_pm_action",
        text="Maintenance…",
        icon="pm_optimise_icon:accent",
        tooltip=(
            "Is planned maintenance worthwhile on each block, and how often? "
            "A formula screens each block, then no PM and several intervals "
            "are run with paired runs. Runs on copies; Apply writes the best "
            "interval in."),
        handler="_open_optimise_pm",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="analyse.optimise_crews",
        attr="_optimise_crews_action",
        text="Crews…",
        icon="crew_optimise_icon:accent",
        tooltip=(
            "How many units of each repair crew or tool are needed to meet an "
            "availability target with 95 % confidence, found with paired runs. "
            "Runs on copies; Apply writes the size in."),
        handler="_open_optimise_crews",
        enabled_when="can_start_batch"),
    CommandSpec(
        id="model.patterns",
        attr="_patterns_action",
        text="Patterns…",
        icon="patterns_icon:accent",
        tooltip=(
            "Build a common arrangement from ordinary blocks: fault isolation, or "
            "a common cause that stops units that back each other up. Uses the "
            "selected blocks, or makes new ones. With a placed pattern selected, "
            "changes its answers."),
        handler="_on_patterns",
        enabled_when="can_use_patterns"),
    CommandSpec(
        id="sim.extract_hierarchy",
        attr="_extract_hierarchy_action",
        text="Extract Hierarchy…",
        icon="extract_hierarchy_icon:accent",
        tooltip=(
            "Save the selected hierarchy as a standalone model (its input always "
            "available) and open it to run on its own. Shows what crosses the "
            "hierarchy's boundary and how each crossing is treated."),
        handler="_on_extract_hierarchy",
        enabled_when="can_extract_hierarchy"),
    CommandSpec(
        id="sim.pause",
        attr="_pause_action",
        text="Pause",
        icon="_bars:text",
        tooltip="Pause or resume the run (F9; Esc also pauses, Esc again stops)",
        handler="_toggle_bg_pause",
        shortcut="F9",
        enabled_when="can_pause"),
    CommandSpec(
        id="sim.stop_run",
        attr="_stop_run_action",
        text="Stop",
        icon="_stop_sq:stop",
        tooltip=("Stop the current run. During Debug ▸ Continue, pause the "
                 "stepped session after the current event"),
        handler="_stop_bg_run",
        enabled_when="run_active"),
    CommandSpec(
        id="sim.end_now",
        attr="_end_now_action",
        text="End Now",
        icon="end_now_icon:stop",
        tooltip=("End the batch at once and throw its runs away. Stop keeps "
                 "the runs already finished, but waits for the ones in "
                 "progress and for their results"),
        handler="_end_bg_run_now",
        enabled_when="background_run"),
    CommandSpec(
        id="sim.jump",
        attr="_jump_action",
        text="Skip to Next Run",
        icon="_skip_end:text",
        tooltip=("While stepping: let this run finish and stop at the next run's first change. "
                 "In a background batch: abandon the current run and start the next one"),
        handler="_jump_bg_run",
        enabled_when="jump_available"),
    CommandSpec(
        id="sim.live_sim",
        attr="_live_sim_action",
        text="Animate",
        icon="animate_icon:accent",
        tooltip=(
            "Animate: a clean run you can watch -- on one core, the diagram "
            "re-coloured as each event happens and the event log streamed "
            "into the Results panel. Debug ▸ Continue is animated too. Off: "
            "full speed, for a run on several cores (the "
            "Cores box). Remembered between sessions; not part of the model."),
        handler="_set_animate",
        on="toggled",
        checkable=True),
    CommandSpec(
        id="sim.speed_slower",
        attr="_speed_slower",
        text="Slower",
        icon="slower_icon:text",
        tooltip="Decrease animation speed ×10",
        handler="_adjust_speed",
        args=(1,)),
    CommandSpec(
        id="sim.speed_reset_1",
        attr="_speed_reset_1",
        text="1x",
        icon="one_evs_icon:text",
        tooltip="Reset to 1 event per second (1 ev/s)",
        handler="_set_speed",
        args=(1.0,)),
    CommandSpec(
        id="sim.speed_faster",
        attr="_speed_faster",
        text="Faster",
        icon="faster_icon:text",
        tooltip="Increase animation speed ×10",
        handler="_adjust_speed",
        args=(-1,)),
    CommandSpec(
        id="sim.speed_reset_max",
        attr="_speed_reset_max",
        text="Max",
        icon="max_icon:text",
        tooltip="Run as fast as possible",
        handler="_set_speed",
        args=(None,)),
    # ---- Debug tab: failure-effects (what-if) commands ---------------
    CommandSpec(
        id="analyse.fev_view",
        attr="_fev_view_action",
        text="Failure Effects",
        icon="fev_icon:accent",
        tooltip=(
            "Failure Effects View: fail and repair blocks by clicking them and see "
            "what happens to the system, with nothing simulated. Click again to leave."),
        handler="_on_fev_toggle",
        on="toggled",
        checkable=True,
        enabled_when="can_fev"),
    CommandSpec(
        id="analyse.fev_fail",
        attr="_fev_fail_action",
        text="Fail",
        icon="fail_icon:stop",
        tooltip=(
            "Fail a block (or an event) NOW. Select one first, or click Fail "
            "then click it. Available in Failure Effects View."),
        handler="_on_fev_fail",
        enabled_when="fev_active"),
    CommandSpec(
        id="analyse.fev_repair",
        attr="_fev_repair_action",
        text="Repair",
        icon="wrench_icon:go",
        tooltip=(
            "Put a failed block (or event) back to Running NOW. Select one "
            "first, or click Repair then click it. Available in Failure "
            "Effects View."),
        handler="_on_fev_repair",
        enabled_when="fev_active"),
    CommandSpec(
        id="analyse.fev_phase_prev",
        attr="_fev_phase_prev_action",
        text="Prev Phase",
        icon="phase_prev_icon:text",
        tooltip="Failure Effects View: go to the previous phase (wraps to the last).",
        handler="_on_fev_phase_prev",
        enabled_when="fev_phased"),
    CommandSpec(
        id="analyse.fev_phase_next",
        attr="_fev_phase_next_action",
        text="Next Phase",
        icon="phase_next_icon:text",
        tooltip="Failure Effects View: go to the next phase (wraps to the first).",
        handler="_on_fev_phase_next",
        enabled_when="fev_phased"),
    CommandSpec(
        id="analyse.fev_goto_phase",
        attr="_fev_goto_phase_action",
        text="Go To Phase…",
        icon="phase_goto_icon:text",
        tooltip="Failure Effects View: choose a phase from the list and go straight to it.",
        handler="_on_fev_goto_phase",
        enabled_when="fev_phased"),
    CommandSpec(
        id="analyse.fev_erase_phase",
        attr="_fev_erase_phase_action",
        text="Clear Failures",
        icon="eraser_icon:text",
        tooltip=(
            "Small eraser: repair every failed or PM block and every failed event, "
            "and stay in this phase. A block that is Idle stays Idle."),
        handler="_on_fev_erase_phase",
        enabled_when="fev_phased"),
    CommandSpec(
        id="analyse.fev_erase_all",
        attr="_fev_erase_all_action",
        text="Reset All",
        icon="reset_all_icon:text",
        tooltip=(
            "Large eraser: everything operating again, back to phase 1."),
        handler="_on_fev_erase_all",
        enabled_when="fev_active"),
    CommandSpec(
        id="analyse.fev_status",
        attr="_fev_status_action",
        text="Report…",
        icon="status_summary_icon:text",
        tooltip=(
            "The failures, their effects and the system status as text, to "
            "read, copy or save. The window follows each change."),
        handler="_on_fev_show_status",
        enabled_when="fev_active"),
    # ---- Results -----------------------------------------------------
    CommandSpec(
        id="results.clear_results",
        attr="_clear_results_action",
        text="Clear Results",
        icon="clear_results_icon:text",
        tooltip="Empty every results tab and return to the placeholder",
        handler="_clear_results_clicked",
        enabled_when="has_results"),
    CommandSpec(
        id="results.save_in_file",
        attr="_save_results_action",
        text="Save Results in File",
        icon="save_results_icon:text",
        tooltip=("Save results in this file: each Save writes the results "
                 "on screen into the .rbdz, so opening it shows them "
                 "again. The file remembers the setting. An .rbds keeps "
                 "the model only."),
        handler="_set_save_results",
        on="toggled",
        checkable=True,
        enabled_when="can_save_results_in_file"),
    CommandSpec(
        id="results.spof",
        attr="_spof_action",
        text="Single-Point Failures",
        icon="spof_icon:warn",
        tooltip=(
            "List every component that alone can fail the system — series "
            "elements; export as a text file"),
        handler="_show_spof_dialog",
        enabled_when="model_open"),
    CommandSpec(
        id="results.domains",
        attr="_domains_action",
        text="Domains…",
        icon="domains_icon:accent",
        tooltip="Domain of each node — which elements' failures can propagate to it",
        handler="_show_domains_dialog",
        enabled_when="model_open"),
    CommandSpec(
        id="results.analytical",
        attr="_analytical_action",
        text="Analytical…",
        icon="list_view_icon:accent",
        tooltip=(
            "Exact reliability or steady-state availability for the static "
            "subset of this model — series, parallel, k-of-n and hierarchies. "
            "No sampling, no model changes."),
        handler="_open_analytic_dialog",
        enabled_when="model_open"),
    CommandSpec(
        id="results.weak_color",
        attr="_weak_color_action",
        text="Weak Links",
        icon="traffic_light_icon:text",
        tooltip=(
            "Colour every block, node, event and hierarchy by its "
            "post-simulation availability, dependability or reliability, "
            "against the model's G/Y and Y/R thresholds; the value is "
            "printed under each element (digits in Preferences ▸ Advanced). "
            "Enable Weak Link in the Run panel's Results to calculate group."),
        handler="_toggle_weak_colors",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.capacity_overlay",
        attr="_capacity_overlay_action",
        text="Capacity",
        icon="gauge_icon:accent",
        tooltip=(
            "Colour each capacity node by its average utilization (Green < "
            "70% · Yellow < 90% · Red ≥ 90%). Needs Capacity analysis and at "
            "least one node without unrestricted flow."),
        handler="_on_capacity_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.cost_overlay",
        attr="_cost_overlay_action",
        text="Cost",
        icon="dollar_icon:accent",
        tooltip=(
            "Colour each block by its total life-cycle cost, relative to the "
            "most expensive block (Green < 1/3 · Yellow < 2/3 · Red ≥ 2/3); "
            "Spread bands it by quartile instead. Needs Cost Analysis."),
        handler="_on_cost_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.spares_overlay",
        attr="_spares_overlay_action",
        text="Spares",
        icon="spare_pool_icon:warn",
        tooltip=(
            "Colour each block Red if it ever ran out of spares or reached "
            "end of life during the run (% of run time and sparing cost on "
            "hover), Green otherwise. Needs Weak Link analysis."),
        handler="_on_spares_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.importance_overlay",
        attr="_importance_overlay_action",
        text="Importance",
        icon="rank_icon:accent",
        tooltip=(
            "Colour each block by its importance, using the measure the "
            "Importance tab ranks by (Vesely–Fussell when it is defined, "
            "since Birnbaum saturates in a series system). Red = highest leverage (≥ ⅔ of the largest value), "
            "Yellow ≥ ⅓, Green below; the value is printed under each "
            "block. This is a RANKING, not a health reading: red means "
            "'fix this first'. Greyed out until the run has importance "
            "measures: switch on Run panel ▸ Results to calculate ▸ "
            "Importance measures and run again."),
        handler="_on_importance_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.downtime_overlay",
        attr="_downtime_overlay_action",
        text="Share of downtime",
        icon="share_icon:accent",
        tooltip=(
            "Colour each block and event by its share of system downtime "
            "(Red from ⅔ of the largest share, Yellow from ⅓), print the "
            "share under it, mark the cause that dominates it with a letter "
            "in the corner, and ring the letter when the runs disagree on "
            "the share. Works out the drivers from the event log when the "
            "Drivers tab has not."),
        handler="_on_downtime_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.lost_capacity_overlay",
        attr="_lost_capacity_overlay_action",
        text="Lost capacity",
        icon="flow_icon:warn",
        tooltip=(
            "Colour each element by its share of the lost flow, with the "
            "main-cause letter and the uncertainty ring as for Share of "
            "downtime, and draw each link into a capacity node as wide as "
            "the flow through that node. Needs Capacity analysis and the "
            "event log."),
        handler="_on_lost_capacity_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.advisor_overlay",
        attr="_advisor_overlay_action",
        text="Advisor findings",
        icon="advisor_layer_icon:warn",
        tooltip=(
            "Mark each element the Advisor has something to say about: "
            "filled by the worst severity (Red error, Yellow warning, blue "
            "advice or note), labelled with how many findings concern it, "
            "and its tooltip lists them. Needs no run."),
        handler="_on_advisor_overlay_toggled",
        on="toggled",
        checkable=True,
        enabled=False),
    CommandSpec(
        id="results.weak_spread",
        attr="_weak_spread_action",
        text="Spread",
        icon="spread_icon:accent",
        tooltip=(
            "Band the ACTIVE colouring by this result set's values: the best "
            "quarter Green, the worst quarter Red, the middle half Yellow. "
            "Applies to Weak Links or Cost; Capacity and Spares use fixed or "
            "flag bands. For Weak Links it sets the two thresholds."),
        handler="_spread_overlay",
        enabled=False),
    CommandSpec(
        id="home.diff",
        attr="_diff_action",
        text="Differences…",
        icon="diff_icon:accent",
        tooltip=(
            "What is different between this model and another: its saved "
            "file (what you have changed), any model, or a recent one -- "
            "parameters and wiring. Nothing is run."),
        handler="_open_diff_dialog",
        enabled_when="model_open"),
    CommandSpec(
        id="results.results_show",
        attr="_results_show_action",
        text="Show Results",
        icon="chart_icon:accent",
        tooltip="Bring the Results panel to the front, full height (Ctrl+Shift+R)",
        handler="_show_results_full",
        shortcut="Ctrl+Shift+R",
        enabled=False),
    CommandSpec(
        id="results.results_float",
        attr="_results_float_action",
        text="Float Window",
        icon="float_window_icon:text",
        tooltip="Open the Results panel as its own resizable window",
        handler="_float_results",
        on="toggled",
        checkable=True,
        enabled=False),
    # ---- View --------------------------------------------------------
    CommandSpec(
        id="view.snap",
        attr="_snap_action",
        text="Snap to Grid",
        icon="snap_grid_icon:accent",
        tooltip=(
            "Align dragged/placed items to the grid (new work only — opened files"
            " are never reshuffled)"),
        handler="_diagram_dock.view.set_snap_enabled",
        on="toggled",
        checkable=True,
        checked=True,
        enabled_when="model_open"),
    CommandSpec(
        id="arrange.lock_positions",
        attr="_lock_positions_action",
        text="Lock Positions",
        icon="lock_icon:accent",
        tooltip=(
            "Fix where everything sits: no dragging of elements, annotations"
            " or link bends, and no nudge, align, flip or auto-layout, until"
            " you unlock. Selecting and editing still work. Saved with the"
            " model."),
        handler="_set_positions_locked",
        on="toggled",
        checkable=True,
        checked=False,
        enabled_when="model_open"),
    CommandSpec(
        id="view.focus_event",
        attr="_focus_event_action",
        text="Focus Event",
        icon="crosshair_icon:accent",
        tooltip=("Follow each step: open the level of the element that "
                 "changed, centre it on the canvas if it is not in view, and "
                 "keep the Live Log on the newest row. Off: the view and the "
                 "log stay where you put them"),
        checkable=True,
        checked=True),
    CommandSpec(
        id="view.data_tables",
        shortcut="Ctrl+Shift+D",
        attr="_data_tables_action",
        text="Data Tables",
        icon="table_grid_icon:text",
        tooltip="Show the Data Tables panel — every block/node in an editable grid",
        checkable=True,
        checked=True),
    CommandSpec(
        id="view.undo_history",
        shortcut="Ctrl+Shift+H",
        attr="_undo_history_action",
        text="Undo History",
        icon="model_history_icon:text",
        tooltip=(
            "Browse the model's retained undo steps and jump to one "
            "(Ctrl+Shift+H); the maximum number kept is set in Preferences"),
        handler="_show_undo_history",
        enabled_when="model_open"),
    CommandSpec(
        id="view.theme",
        attr="_theme_action",
        text="Dark Theme",
        icon="half_theme_icon:text",
        tooltip="Toggle light/dark theme",
        handler="_toggle_theme",
        on="toggled",
        checkable=True,),
    CommandSpec(
        id="view.prefs",
        shortcut="Ctrl+,",
        attr="_prefs_action",
        text="Preferences…",
        icon="preferences_icon:text",
        tooltip="Preferences: defaults for new models, working habits, advanced and developer options",
        handler="_show_preferences"),
    CommandSpec(
        id="view.explorer_toggle",
        shortcut="Ctrl+Shift+E",
        attr="_explorer_toggle_action",
        text="Model Explorer",
        icon="explorer_dock_icon:text",
        tooltip=("Show the Model Explorer — every element of the model as a "
                 "tree, by hierarchy"),
        checkable=True),
    CommandSpec(
        id="view.inspector_toggle",
        shortcut="Ctrl+Shift+I",
        attr="_inspector_toggle_action",
        text="Inspector",
        icon="inspector_dock_icon:text",
        tooltip=("Show the Inspector — the values of the selected element, "
                 "or of the model when nothing is selected"),
        checkable=True),
    CommandSpec(
        id="view.library_toggle",
        shortcut="Ctrl+Shift+L",
        attr="_library_toggle_action",
        text="Part Library",
        icon="library_dock_icon:text",
        tooltip=(
            "Show the Part Library — reusable assemblies and part types, "
            "tabbed beside the Model Explorer"),
        checkable=True),
    CommandSpec(
        id="view.fev_inspector_toggle",
        attr="_fev_inspector_toggle_action",
        text="Failure Effects",
        icon="fev_panel_icon:accent",
        tooltip=(
            "Show the Failure Effects panel — the live system state, failures, "
            "effects and capacity while Failure Effects View is open"),
        checkable=True,
        enabled=False,
        enabled_when="fev_active"),
    CommandSpec(
        id="view.results_toggle",
        attr="_results_toggle_action",
        text="Results",
        icon="results_dock_icon:text",
        tooltip="Show the Results panel — what the last run found",
        checkable=True),
    CommandSpec(
        id="view.run_toggle",
        attr="_run_toggle_action",
        text="Run",
        icon="run_panel_icon:text",
        tooltip=(
            "Show the Run panel — trials, termination, analyses and recording for"
            " the next run"),
        checkable=True),
    CommandSpec(
        id="view.breakpoints_toggle",
        shortcut="Ctrl+Shift+B",
        attr="_breakpoints_action",
        text="Breakpoints",
        icon="breakpoint_icon:text",
        tooltip=("Show the Breakpoints panel: multiple conditions, enabled/"
                 "disabled state and the set saved with this model"),
        checkable=True,
        enabled_when="model_open"),
    CommandSpec(
        id="view.live_log_toggle",
        attr="_live_log_toggle_action",
        text="Live Log",
        icon="log_icon:text",
        tooltip=(
            "Show the Live Log — the event list of a stepped or animated "
            "run, tabbed beside the Inspector"),
        checkable=True,
        enabled=False,
        enabled_when="live_session"),
    CommandSpec(
        id="view.advisor_toggle",
        shortcut="Ctrl+Shift+A",
        attr="_advisor_toggle_action",
        text="Advisor",
        icon="advisor_icon:text",
        tooltip=(
            "Show the Advisor — what looks wrong or unwise in the model, why, "
            "and what to do about it"),
        checkable=True),
    CommandSpec(
        id="view.tags_toggle",
        shortcut="Ctrl+Shift+T",
        attr="_tags_toggle_action",
        text="Tags",
        icon="tags_dock_icon:text",
        tooltip=(
            "Show the Tags panel — name, colour and apply component tags "
            "while you select on the canvas. Tag Colours shows them on the "
            "canvas"),
        checkable=True),
    CommandSpec(
        id="view.reset_layout",
        attr="_reset_layout_action",
        text="Reset Panels",
        icon="reset_layout_icon:text",
        tooltip=("Put every panel back where it starts: docked, open and full size. The saved layout is "
                 "forgotten too"),
        handler="reset_layout"),
    CommandSpec(
        id="view.left_dock",
        attr="_left_dock_toggle_action",
        text="Collapse or Expand the Left Dock",
        icon="left_dock_icon:text",
        tooltip=("Collapse the left dock to a strip that names its panels, or open it again"),
        handler="_toggle_dock",
        args=("left",)),
    CommandSpec(
        id="view.right_dock",
        attr="_right_dock_toggle_action",
        text="Collapse or Expand the Right Dock",
        icon="right_dock_icon:text",
        tooltip=("Collapse the right dock to a strip that names its panels, or open it again"),
        handler="_toggle_dock",
        args=("right",)),
    CommandSpec(
        id="view.bottom_dock",
        attr="_bottom_dock_toggle_action",
        text="Collapse or Expand the Bottom Dock",
        icon="bottom_dock_icon:text",
        tooltip=("Collapse the bottom dock to its tabs, or open it again"),
        handler="_toggle_dock",
        args=("bottom",)),
    # ---- Help --------------------------------------------------------
    CommandSpec(
        id="help.guide",
        attr="_guide_action",
        text="User Guide",
        icon="guide_icon:accent",
        tooltip=(
            "Open the User Guide: reliability simulation from "
            "scratch, with companion models"),
        handler="_open_doc",
        args=(help_targets.GUIDE,)),
    CommandSpec(
        id="help.manual",
        attr="_manual_action",
        text="Reference Manual",
        icon="manual_icon:accent",
        tooltip=(
            "Open the field-by-field reference: every ribbon control, dialog "
            "setting and workflow. Tip: F1 jumps straight to the section for the "
            "focused dock or dialog"),
        handler="_open_doc",
        args=(help_targets.MANUAL,)),
    CommandSpec(
        id="help.mcp",
        attr="_mcp_docs_action",
        text="AI Assistant",
        icon="chain_link_icon:accent",
        tooltip=(
            "Set up an AI assistant over MCP (Claude Code, Claude Desktop, "
            "OpenCode, ...): opens the documentation"),
        handler="_open_doc",
        args=(help_targets.MCP,)),
    CommandSpec(
        id="help.formulas",
        attr="_formulas_action",
        text="Formulas",
        icon="formulas_icon:accent",
        tooltip=(
            "Reliability formulas quick reference — every metric the engine "
            "reports (availability, MTBDE, MDT, reliability, SEM), the "
            "distribution table, and the limits of an RBD model, all on one page"),
        handler="_open_doc",
        args=(help_targets.FORMULAS,)),
    CommandSpec(
        id="help.pdf",
        attr="_pdf_manual_action",
        text="PDF Manual",
        icon="pdf_manual_icon:accent",
        tooltip=(
            "Open the complete PDF manual: the tutorial, the reference, "
            "keyboard shortcuts, formulas and the appendices"),
        handler="_open_pdf_manual"),
    CommandSpec(
        id="help.shortcuts",
        attr="_shortcuts_action",
        text="Keyboard Shortcuts",
        icon="keyboard_icon:accent",
        tooltip="Every shortcut key, one page",
        handler="_open_shortcuts"),
    CommandSpec(
        id="help.about",
        attr="_about_action",
        text="About",
        icon="about_icon:accent",
        tooltip="About RAPTOR Studio — version, credits and licence",
        handler="_show_about"),
    CommandSpec(
        id="help.report_issue",
        attr="_report_issue_action",
        text="Report Issue",
        icon="report_issue_icon:accent",
        tooltip=(
            "Report a bug or request a feature — opens the GitHub issue tracker "
            "with a new, prefilled issue"),
        handler="_report_issue"),
    # ---- History (built by the undo stack; see the "undo"/"redo" factories)
    CommandSpec(
        id="home.undo",
        attr="_undo_action",
        text="Undo",
        icon="undo_icon:text",
        tooltip="Undo the last edit (Ctrl+Z)",
        handler="_refresh_data_tables",
        standard_key="Undo",
        factory="undo"),
    CommandSpec(
        id="home.redo",
        attr="_redo_action",
        text="Redo",
        icon="redo_icon:text",
        tooltip="Redo an undone edit (Ctrl+Shift+Z / Ctrl+Y)",
        handler="_refresh_data_tables",
        standard_key="Redo",
        # Documented (docs/KEYBOARD_SHORTCUTS.md) and named in the tooltip,
        # but not part of the standard Redo keys on Linux desktops.
        more_shortcuts=("Ctrl+Y",),
        factory="redo"),
)


def _p(title: str, index_attr: str, *groups: Group) -> Page:
    return Page(title, index_attr, groups)


#: The full-page File view (`ui/backstage.py`), opened by the File button
#: left of the tabs, as in Office: (section title, command ids). Commands
#: here are placed as surely as those on a ribbon page.
BACKSTAGE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("File", ("file.new", "file.open", "file.save",
              "file.save_as", "file.remove_results",
              "file.save_version", "file.history",
              "file.close_file",
              "file.quit", "home.diff")),
    # Other tools' files: one tile per format, so a new importer is one
    # more id here. Availability Workbench opens a new model; a data table
    # (.xlsx/.ods) updates the open one, and is also under Data ▸ Bulk Edit.
    ("Import", ("file.import_awb", "data.import_table",
                "data.import_template")),
    # U22: one Export (the file type picks what is written), then Export
    # Tables for choosing tables; the single-type commands stay in the
    # command palette and on their shortcuts.
    ("Print and Export", ("file.print", "file.export", "file.export_awb",
                          "file.preview_awb", "file.export_awb_normalized",
                          "file.export_tables", "file.copy_view",
                          "file.share_safe")),
)

#: Commands with a top level entry in the File view's nav column, after
#: the pages (so a documentation link is not buried in a section that is
#: about printing and exporting).
BACKSTAGE_ACTIONS: tuple[str, ...] = ("help.mcp",)


#: Tab order is list order; within a group, left to right. A large button
#: is a column of its own; small ones stack three to a column.
LAYOUT: tuple[Page, ...] = (
    # One first tab for building the model. Home used to hold only the
    # clipboard, Undo/Redo (also on the quick-access bar, always visible)
    # and Project Settings/Issues -- model commands, split from the rest of
    # the model's by a tab.
    _p("Model", "_model_page_index",
       Group("Clipboard", (Btn("home.paste", True), Btn("home.cut"),
                           Btn("home.copy"), Btn("home.duplicate"),
                           Btn("home.select_all")),
             # Duplicate in Parallel, Array and Paste Special live in the
             # canvas menu's Duplicate submenu, their shortcuts and command
             # search: four more buttons pushed Build off a 1280 px ribbon.
             priority=2),
       Group("Tools", (Btn("model.select", True), Btn("model.connect", True))),
       Group("Build", (Btn("model.add_block", True),
                       Btn("model.add_node", True),
                       Btn("model.add_event", True),
                       Btn("model.add_hier", True),
                       # one column of three small buttons; alone between
                       # the large ones Quick Add left a gap
                       Btn("model.quick_add"),
                       Btn("model.collapse"), Btn("model.delete"))),
       # Project Health is on Data (Bulk Edit): a fourth large button here
       # made the busiest tab shrink its Model group at 1280 px.
       Group("Model", (Btn("home.syscfg", True), Btn("home.validate", True)),
             priority=4),
       # Annotations are put on the canvas like elements, so they sit
       # beside Build; what is done to them afterwards is on Arrange.
       Group("Annotate", (Btn("arrange.anno_text", True),
                          Btn("arrange.anno_rect"),
                          Btn("arrange.anno_ellipse"),
                          Btn("arrange.anno_arrow"),
                          Btn("arrange.anno_image")), priority=3),
       Group("Hierarchy", (Btn("model.import_rbd"),
                           Btn("sim.extract_hierarchy"),
                           # a large button in Build shrank this group at
                           # 1600 px; here it fills a free place
                           Btn("model.patterns"),
                           Btn("model.hier_up"), Btn("model.hier_home"),
                           Custom("_build_goto_combo")), priority=2)),
    _p("Arrange", "_arrange_page_index",
       Group("Layout", (Btn("model.auto_layout", True),
                        Custom("_build_layout_settings"),
                        Btn("view.snap"), Btn("arrange.lock_positions"))),
       Group("Order", (Btn("arrange.order_front"),
                       Btn("arrange.order_forward"),
                       Btn("arrange.order_backward"),
                       Btn("arrange.order_back"))),
       Group("Align", (Custom("_build_align_button"),
                       Btn("arrange.flip_h"), Btn("arrange.flip_v")))),
    _p("Data", "_data_page_index",
       Group("Reliability Data", (Btn("data.phases", True),
                                  Custom("_build_rates_button"),
                                  Custom("_build_pool_buttons")), priority=4),
       Group("Bulk Edit", (Btn("data.block_defaults", True),
                           Btn("data.mass_edit", True),
                           Btn("data.tags", True),
                           Btn("data.import_table", True),
                           Btn("data.own_streams", True),
                           Btn("home.health", True)), priority=2),
       Group("Library", (Btn("data.export_library"),
                         Btn("data.import_library")), priority=1)),
    # Many runs at once, each answering a question about the model: what a
    # change would do, which inputs matter, what to hold and how often to
    # maintain, and how it compares with other models. All run on copies.
    _p("Analyse", "_analyse_page_index",
       # The exact answer first: one solve, no trials, so it is the
       # quickest check before the many-run analyses beside it.
       Group("Exact", (Btn("results.analytical", True),), priority=1),
       Group("What If", (Btn("analyse.whatif", True), Btn("sim.recommend", True)),
             priority=4),
       Group("Sensitivity", (Btn("analyse.sensitivity", True), Btn("sim.sweep", True)),
             priority=3),
       Group("Optimise", (Btn("analyse.optimise_spares", True),
                          Btn("analyse.optimise_pm", True),
                          Btn("analyse.optimise_crews", True)), priority=2),
       Group("Compare", (Btn("sim.compare", True),), priority=1)),
    _p("Simulate", "_simulate_page_index",
       # Run and Animate side by side: Animate is the run mode (one core,
       # watched); off, Run uses the cores shown right beside it.
       Group("Run", (Btn("sim.run", True), Btn("sim.live_sim", True),
                     Custom("_build_trials_box"), Custom("_build_cores_box"),
                     Btn("sim.run_settings"), Btn("sim.precision"))),
       Group("Control", (Btn("sim.pause"), Btn("sim.stop_run", menu=("sim.end_now",)),
                         Btn("sim.jump")), priority=4),
       # Analyses are run settings and live in the Run panel's Analysis
       # box. No second set of toggles on the ribbon.
       Group("Animation", (Custom("_build_speed_controls"),), priority=1)),
    # Stepping and what-if failures are one activity -- pause, fail a block,
    # step on, repair it -- so they share a tab instead of making the user
    # cross between two. (Raptor 7 keeps its Failure Effects view a
    # sibling of the Simulation view, not a step removed from it.)
    _p("Debug", "_debug_page_index",
       Group("Step", (Btn("sim.step", True), Btn("sim.step_continue", True),
                      Btn("sim.step_next_time", True),
                      Btn("sim.step_continue_all", True),
                      Btn("sim.step_finish", True),
                      Custom("_build_step_menu"), Btn("sim.restart_step"),
                      Btn("sim.step_pause"), Btn("sim.terminate"),
                      Btn("view.focus_event")),
             # Below Step Settings: its large buttons turn small before
             # the values beside them fold into a popup.
             priority=3),
       # Where a debug session starts: a large button of its own, not a
       # small one among the step values (beginners looked for it here).
       Group("Breakpoints", (Btn("view.breakpoints_toggle", True),),
             priority=4),
       # The values More Steps uses, beside it (they were a column of the
       # Run panel, among the settings of an ordinary run).
       Group("Step Settings", (Custom("_build_step_settings"),), priority=4),
       Group("Failure Effects", (Btn("analyse.fev_view", True),
                                 Btn("analyse.fev_fail"),
                                 Btn("analyse.fev_repair"),
                                 Btn("analyse.fev_status"),
                                 Btn("analyse.fev_erase_phase"),
                                 Btn("analyse.fev_erase_all")), priority=3),
       Group("Phase", (Btn("analyse.fev_phase_prev"),
                       Btn("analyse.fev_phase_next"),
                       Btn("analyse.fev_goto_phase")), priority=2)),
    _p("Results", "_results_page_index",
       Group("Show", (Btn("results.results_show", True),
                      Btn("results.results_float", True),
                      Btn("results.spof"), Btn("results.domains"))),
       # What stays with the model: results saved in the .rbdz, taken
       # out of it, or cleared from the screen.
       Group("Keep", (Btn("results.save_in_file"),
                      Btn("file.remove_results"),
                      Btn("results.clear_results"))),
       Group("Show on Canvas", (Custom("_build_overlay_control"),)),
       # Spread belongs with the band controls: it changes the active
       # overlay's bands (Weak Links or Cost), not the overlay itself.
       Group("Bands", (Custom("_build_weak_link_settings"),
                       Btn("results.weak_spread", True)), priority=2)),
    _p("View", "_view_page_index",
       Group("Zoom and Show", (Btn("arrange.fit", True),
                      Btn("arrange.zoom_selection", True),
                      Btn("arrange.zoom_in"), Btn("arrange.zoom_out"),
                      # Zoom Percent is in the menu of the zoom box on the
                      # canvas; without it these are two full columns.
                      Btn("arrange.zoom_hierarchy"),
                      Btn("view.show_annotations"),
                      Btn("view.show_comment_notes"),
                      Btn("view.state_legend")), priority=4),
       # Three docks, each with a list of its panels to tick (`DockMenu`),
       # instead of a button per panel: two of the eleven never had one.
       Group("Panels", (Custom("_build_dock_buttons"),
                        Btn("view.reset_layout", True)),
             priority=3),
       # Focus, Tag Colours and Preferences share one column: with
       # Preferences large the tab did not fit 1280 px on CI fonts
       Group("Appearance", (Btn("view.theme", True), Btn("view.focus"),
                            Btn("view.tag_colours"),
                            Btn("view.prefs"),
                            Custom("_build_link_routing_settings"),
                            Custom("_build_block_labels_settings")),
             priority=2)),
    _p("Help", "_help_page_index",
       Group("Documentation", (Btn("help.guide", True),
                               Btn("help.manual", True),
                               Btn("help.formulas", True),
                               Btn("help.pdf"),
                               Btn("help.mcp"),
                               Btn("help.shortcuts", True)), priority=4),
       Group("Support", (Btn("help.about", True),
                         Btn("help.report_issue", True)), priority=2)),
)


#: The commands that show and hide a panel. Run a Command marks them, as
#: "Run" and "Results" are also what other commands are called.
PANEL_COMMANDS: frozenset[str] = frozenset({
    "view.explorer_toggle", "view.library_toggle", "view.breakpoints_toggle",
    "view.inspector_toggle", "view.advisor_toggle", "view.tags_toggle",
    "view.fev_inspector_toggle", "view.live_log_toggle",
    "view.results_toggle", "view.data_tables", "view.run_toggle"})


#: The headings of Run a command's empty list, in ribbon order. "File" is
#: the File view; the rest are the ribbon pages.
PALETTE_ORDER: tuple[str, ...] = ("File", *(page.title for page in LAYOUT))

#: Where a shortcut- or menu-only command is grouped when it has no button
#: on a page. The prefix is the old tab the id grew up on; most of these
#: now belong to a differently named page or the File view. Explicit
#: entries win, because `arrange.actual_size` lives in View.
_PALETTE_PREFIX: dict[str, str] = {
    "file": "File",
    "home": "Model",
    "model": "Model",
    "arrange": "Arrange",
    "data": "Data",
    "sim": "Simulate",
    "analyse": "Analyse",
    "results": "Results",
    "view": "View",
    "help": "Help",
}
_PALETTE_EXCEPTIONS: dict[str, str] = {
    "arrange.actual_size": "View",
    # Run to time is in Debug ▸ Step ▸ More Steps, under a Custom control.
    "sim.run_to": "Debug",
}


def palette_areas() -> dict[str, str]:
    """The Run a command heading for every command in the palette.

    A command goes under the page that shows it -- or, when it is only on
    a menu or a shortcut, under the page whose subject it shares. The
    caller (the palette) decides the order of the headings; this table
    only says which one applies.
    """
    areas: dict[str, str] = {}
    for page in LAYOUT:
        for group in page.groups:
            for item in group.items:
                if isinstance(item, Btn):
                    areas[item.id] = page.title
    for _title, ids in BACKSTAGE:
        for command_id in ids:
            areas.setdefault(command_id, "File")
    for command_id in BACKSTAGE_ACTIONS:
        areas.setdefault(command_id, "Help")
    for spec in COMMANDS:
        prefix = spec.id.split(".", 1)[0]
        areas.setdefault(spec.id, _PALETTE_EXCEPTIONS.get(
            spec.id, _PALETTE_PREFIX.get(prefix, "Help")))
    return areas
