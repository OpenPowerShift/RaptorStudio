# frozen_string_literal: true

# What the RAPTOR Studio manual adds to Asciidoctor PDF.  The build loads it
# with `-r`; colours, sizes and spacing stay in raptor-studio-theme.yml.
#
# * Part openers: a band with the part's name, then a list of its chapters.
# * Chapter openers: the chapter number as a small label above the title.
# * Facts panel: the Where / Available / Undo list that opens a reference
#   entry, kept together on one page.
# * Tables: a column of numbers is right-aligned, on the decimal point where
#   the numbers of decimals differ, with its heading over it.
# * Cross-references: "Trials to Precision (p. 388)", so that they work on paper.
# * Index entries from the `indexterms` attribute of a section.

require_relative 'table_numbers'

module RaptorStudioManual
  NBSP = "\u00a0"

  # A page number inside a line of text is not known until the whole book has
  # been laid out.  The text reserves room for it; this remembers where, and
  # `ink_page_references` writes the number at the end.
  module PageReferenceMarker
    def render_behind fragment
      return super unless fragment.format_state[:type] == :pageref
      pdf = fragment.document
      unless pdf.scratch?
        box = fragment.absolute_bounding_box
        pdf.defer_page_reference (fragment.format_state[:name].delete_prefix 'pageref:'),
          right: box[2], baseline: fragment.absolute_bounding_box[1] + fragment.descender, size: fragment.size || pdf.font_size,
          suffix: (fragment.text.delete '0')
      end
      fragment.conceal # and keep its width
    end
  end
  Asciidoctor::PDF::FormattedText::InlineDestinationMarker.singleton_class.prepend PageReferenceMarker

  # Asciidoctor PDF draws space round a piece of code, but leaves it out when it
  # decides where a line breaks.  A line with several pieces then ran past the
  # margin, or out of its table cell.
  module CountCodePadding
    def add_fragment_to_line fragment
      if !fragment.empty? && fragment != ?\n && (offset = @arranger.current_format_state[:border_offset])
        @accumulated_width += offset * 2
      end
      super
    end
  end
  Prawn::Text::Formatted::LineWrap.prepend CountCodePadding

  class Converter < (Asciidoctor::Converter.for 'pdf')
    register_for 'pdf'

    FACT_TERMS = ['Where', 'Shortcut', 'Available', 'Undo', 'Terminal'].freeze

    def convert_document doc
      @page_references = []
      @destination_pages = {}
      super
      ink_page_references
      declare_language doc
      nil
    end

    # Asciidoctor PDF reads `:lang:` for its own words only.  A screen reader
    # takes the language to read in from the catalog.
    def declare_language doc
      state.store.root.data[:Lang] = ::PDF::Core::LiteralString.new (doc.attr 'lang', 'en')
    end

    # -- openers ----------------------------------------------------------

    def ink_part_title node, title, opts = {}
      label, _, name = title.partition ' — '
      name, label = label, nil if name.empty?
      band = @theme.part_band_height
      unless scratch?
        @disable_running_content[:header] << page_number
        canvas do
          save_graphics_state do
            fill_color @theme.part_band_color
            fill_rectangle [0, page_height], page_width, band
            fill_color @theme.part_rule_color
            fill_rectangle [0, page_height - band], page_width, @theme.part_rule_width
          end
        end
      end
      float do
        move_cursor_to bounds.top + page_margin_top - band + @theme.part_band_padding + (height_of_part_title label, name)
        ink_part_label label if label
        ink_prose name, color: @theme.part_title_font_color, size: @theme.part_title_font_size, align: :left, margin: 0, line_height: 1.1
      end
      move_cursor_to bounds.top + page_margin_top - band - @theme.part_margin_bottom
    end

    def height_of_part_title label, name
      height = height_of_typeset_text name, size: @theme.part_title_font_size, line_height: 1.1
      label ? height + (@theme.part_label_font_size * 2) : height
    end

    def ink_part_label label
      ink_prose label.upcase, color: @theme.part_label_font_color, size: @theme.part_label_font_size,
        character_spacing: 1.5, align: :left, margin_top: 0, margin_bottom: @theme.part_label_font_size * 0.5
    end

    def ink_chapter_title node, title, opts = {}
      number, name = split_chapter_title node, title
      if number
        ink_prose number.upcase, color: @theme.chapter_label_font_color, size: @theme.chapter_label_font_size,
          character_spacing: 1.2, align: :left, margin_top: 0, margin_bottom: 3
      end
      super node, name, (number ? (opts.merge margin_top: 0) : opts)
      return if scratch?
      float do
        move_up @theme.heading_h2_margin_bottom * 0.62
        save_graphics_state do
          fill_color @theme.chapter_rule_color
          fill_rectangle [bounds.left, cursor], @theme.chapter_rule_length, @theme.chapter_rule_width
        end
      end
    end

    def split_chapter_title node, title
      return [nil, title] unless node.context == :section && node.numbered && node.caption != ''
      match = /\A((?:Chapter|Appendix) [0-9A-Z]+)[.:] (.+)\z/m.match title
      match ? [match[1], match[2]] : [nil, title]
    end

    # `[.part-contents]` on a paragraph in a part's introduction: the chapters
    # of the part, under the `stage` each group of them belongs to.
    def convert_paragraph node, opts = nil
      unless node.role? 'part-contents'
        keep_lines_together node
        return super
      end
      part = node.parent
      part = part.parent until part.context == :section
      theme_font :part_contents do
        move_down 6 unless part.sections[0].attr? 'stage'
        part.sections.each do |chapter|
          if (stage = chapter.attr 'stage')
            ink_prose stage, style: :bold, color: @theme.part_contents_stage_font_color, margin_top: 9, margin_bottom: 3
          end
          ink_part_entry chapter
        end
      end
    end

    # Do not leave the first line of a paragraph at the foot of a page, or carry
    # only its last line to the next one.  Prawn has no such rule.
    def keep_lines_together node
      line = @font_size * @base_line_height
      return if at_page_top? || cursor > line * 6 || bounds.instance_of?(Prawn::Document::ColumnBox)
      lines = ((height_of_typeset_text node.content, inline_format: true) / line).round
      fit = (cursor / line).floor
      advance_page if lines > fit && (fit < 2 || (lines - fit < 2 && lines < 5))
    end

    # A titled box needs room for more than its title.
    def convert_admonition node
      start_box_with_room node
      super
    end

    def convert_sidebar node
      start_box_with_room node
      super
    end

    def start_box_with_room node
      advance_page if node.title? && !at_page_top? && cursor < @theme.table_min_height
    end

    def ink_part_entry chapter
      number = chapter.numbered ? chapter.numeral.to_s : ''
      anchor = derive_anchor_from_id chapter.id
      advance_page if cursor < @font_size * 2
      top = cursor
      indent 0, bounds.width - 26 do
        ink_prose number, align: :right, margin: 0, color: @theme.part_contents_number_font_color
      end
      left_on = cursor
      move_cursor_to top
      indent 36, 40 do
        ink_prose %(<a anchor="#{anchor}">#{chapter.title}</a>), align: :left, margin: 0
      end
      bottom = [cursor, left_on].min
      move_cursor_to top
      ink_prose %(<a id="pageref:#{anchor}" type="pageref">000</a>), align: :right, margin: 0
      move_cursor_to bottom
      stroke_horizontal_rule @theme.table_border_color, line_width: 0.4 unless scratch?
      move_down 3
    end

    # -- facts panel --------------------------------------------------------

    def convert_dlist node
      return super unless node.style == 'horizontal' && (facts? node)
      node.set_option 'unbreakable'
      node.define_singleton_method(:nested?) { true } # no paragraph space inside the panel
      arrange_block node do |extent|
        tare_first_page_content_stream { theme_fill_and_stroke_block :facts, extent }
        pad_box @theme.facts_padding do
          theme_font(:facts) { super node }
        end
      end
      theme_margin :block, :bottom, (next_enclosed_block node)
    end

    # A heading, its facts panel and the first lines of text go together.
    def arrange_heading node, title, opts
      first = node.context == :section && node.blocks[0]
      if first && first.context == :dlist && first.style == 'horizontal' && (facts? first)
        lines = first.items.size + 10
        advance_page if !at_page_top? && cursor < lines * @font_size * @base_line_height
      end
      super
    end

    def facts? node
      node.items.all? {|terms, _| FACT_TERMS.include? terms[0].text }
    end

    # -- contents ---------------------------------------------------------

    def ink_toc_level entries, *rest
      entries.each do |entry|
        move_down @theme.toc_part_margin_top if entry.level.zero? && !at_page_top?
        super [entry], *rest
      end
    end

    # -- tables ---------------------------------------------------------------

    def convert_table node
      unless node.attr? 'numbers-aligned'
        node.set_attr 'numbers-aligned', ''
        Numbers.align_table node
      end
      # A table that starts at the foot of a page with one row under its heading
      # is easy to miss, and its other rows look like a different table.
      advance_page if !at_page_top? && cursor < @theme.table_min_height && node.rows[:body].size > 1
      widen_narrow_columns node
      super
    end

    # A column narrower than its longest word would split that word over two
    # lines.  Give it the room it lacks, from the column with the most to spare.
    def widen_narrow_columns node
      return if (node.attr? 'columns-widened') || (node.option? 'autowidth')
      node.set_attr 'columns-widened', ''
      shares = node.columns.map {|it| (it.attr 'colpcwidth', 0).to_f }
      return if shares.any?(&:zero?)
      full = bounds.width * (node.attr 'tablepcwidth', 100).to_f / 100
      needs = (longest_words node).map {|_, width| (width + (@theme.table_cell_padding * 2) + 1) * 100 / full }
      shares.each_index do |index|
        next unless (lack = needs[index] - shares[index]) > 0
        donor = shares.each_index.max_by {|it| shares[it] - needs[it] }
        if shares[donor] - needs[donor] < lack
          log :warn, %(table column #{index + 1} is too narrow for "#{(longest_words node)[index][0]}" (#{node.title || node.parent.title}))
          next
        end
        shares[donor] -= lack
        shares[index] += lack
      end
      keep_code_names_whole node, shares, needs, full
      node.columns.each_with_index {|it, index| it.set_attr 'colpcwidth', shares[index] }
    end

    # A name such as analytical_analysis stays on one line if another column has
    # the room.  If none has, the name breaks: that is no fault.
    def keep_code_names_whole node, shares, needs, full
      body = node.rows[:body] + node.rows[:foot]
      wants = shares.each_index.map do |index|
        texts = body.map {|row| row[index] }.compact.reject {|it| it.style == :asciidoc || (it.colspan || 1) > 1 }.map {|it| it.text.to_s }
        width = 0
        font @theme.codespan_font_family, size: @theme.codespan_font_size do
          width = texts.flat_map {|it| Numbers.code_names it }.map {|it| width_of it }.max || 0
        end
        [needs[index], (width + (@theme.codespan_border_offset * 2) + (@theme.table_cell_padding * 2) + 1) * 100 / full].max
      end
      shares.each_index do |index|
        next unless (lack = wants[index] - shares[index]) > 0
        donor = shares.each_index.max_by {|it| shares[it] - wants[it] }
        next if shares[donor] - wants[donor] < lack
        shares[donor] -= lack
        shares[index] += lack
      end
    end

    # For each column, the widest word in it and its width.
    def longest_words node
      head = node.rows[:head]
      theme_font :table do
        node.columns.each_index.map do |index|
          (head + node.rows[:body] + node.rows[:foot]).flat_map do |row|
            cell = row[index]
            next [] if !cell || cell.style == :asciidoc || (cell.colspan || 1) > 1
            bold = cell.style == :header || (head.include? row) || (cell.text.to_s.include? '<strong>')
            (Numbers.words cell.text.to_s).map {|it| [it, (width_of it, size: @font_size, style: (bold ? :bold : :normal))] }
          end.max_by {|it| it[1] } || ['', 0]
        end
      end
    end

    # -- cross-references -------------------------------------------------

    def convert_inline_anchor node
      node.add_role 'external' if node.type == :link
      result = super
      return result unless node.type == :xref && !node.attributes['path'] && (refid = node.attributes['refid'])
      return result if node.parent.context == :section || (node.document.attr? 'no-page-references')
      # The bracket goes with the number: a line may break between two pieces of
      # text, and would leave the bracket alone on the next line.
      anchor = derive_anchor_from_id refid
      room = '0' * (digits_to_reserve node.parent, anchor)
      %(#{result} <font size="0.88em">(p.#{NBSP}<a id="pageref:#{anchor}" type="pageref">#{room})</a></font>)
    end

    # How many digits the page number of `anchor` will have.  A page already laid
    # out is known.  A later one is estimated from how far on it is in the source.
    # The estimate is never short, because a number must not run into the text.
    def digits_to_reserve from, anchor
      (@reserved_digits ||= {})[[from.object_id, anchor]] ||= begin
        offset = @index.start_page_number - 1
        if (page = (@destination_pages || {})[anchor])
          number = page - offset
        else
          here = page_number - offset
          position = (block_positions from.document)
          at, target = position[block_above from], position[anchor]
          number = at && target && at > 50 && here > 5 ? here * target / at * 1.2 : 100
        end
        number < 1 ? 3 : [number.to_i.to_s.length, 3].min
      end
    end

    def block_above node
      node = node.parent until node.nil? || node.context == :section || node.context == :document
      node && node.id ? (derive_anchor_from_id node.id) : nil
    end

    # The number of blocks before each section.
    def block_positions doc
      doc = doc.parent_document while doc.nested?
      @block_positions ||= doc.find_by.each_with_index.each_with_object({}) do |(block, at), positions|
        positions[derive_anchor_from_id block.id] ||= at if block.id
      end
    end

    def add_dest name, dest
      @destination_pages[name] ||= page_number if @destination_pages && !scratch?
      super
    end

    def defer_page_reference anchor, at
      @page_references << (at.merge anchor: anchor, page: page_number, font: font_family, color: @font_color)
    end

    def ink_page_references
      offset = @index.start_page_number - 1
      last = page_number
      @page_references.each do |ref|
        unless (target = @destination_pages[ref[:anchor]])
          log :warn, %(no page for the cross-reference to #{ref[:anchor]})
          next
        end
        number = target - offset
        label = (number < 1 ? (Asciidoctor::PDF::RomanNumeral.new target, :lower) : number).to_s + ref[:suffix]
        go_to_page ref[:page]
        font ref[:font], size: ref[:size] do
          canvas do
            fill_color ref[:color]
            draw_text label, at: [ref[:right] - (width_of label), ref[:baseline]]
          end
        end
      end
      go_to_page last
    end

    # -- index ---------------------------------------------------------------

    def add_dest_for_block node, **opts
      super
      return if scratch? || node.context != :section || !(terms = node.attr 'indexterms')
      terms.split(';').map(&:strip).each do |term|
        anchor = @index.next_anchor_name
        names = term.split(' > ').map {|it| parse_text (it.gsub '<', '&lt;'), inline_format: [normalize: true] }
        @index.store_term names, { anchor: anchor }
        add_dest anchor, (dest_xyz 0, y)
        @index.link_dest_to_page anchor, page_number
      end
    end
  end
end
