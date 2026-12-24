# frozen_string_literal: true

# Finds the columns of numbers in a table and lines them up.  Used by
# raptor_pdf.rb; it needs nothing but Ruby, so the tests can call it alone.
module RaptorStudioManual
  FIGURE_SPACE = "\u2007"      # as wide as a digit
  PUNCTUATION_SPACE = "\u2008" # as wide as a full stop

  # Column alignment for tables of values.
  module Numbers
    UNIT = '%|‰|×|x|s|min|h|hours?|days?|weeks?|months?|years?|k|M|kW|MW|MWh|GWh|kV|km|m|mm|pt|px|kB|MB|GB'
    NUMBER = /\A(?<lead>[~≈<>≤≥±+\-−–]?[$€£]?)(?<int>\d{1,3}(?:[,\u202f\u00a0]\d{3})+|\d+)(?:\.(?<frac>\d+))?(?<unit>\s*(?:#{UNIT}))?\z/
    # A cell that says "no value" does not stop a column being a column of numbers.
    EMPTY = ['', '-', '–', '—', '…', 'n/a', 'none'].freeze
    # Past this, padding to the longest fraction leaves more space than sense.
    MAX_PAD = 4
    MAX_CODE_NAME = 24

    module_function

    def plain text
      text.gsub(%r{</?(?:strong|em)[^>]*>}, '').gsub('&#8201;', ' ').gsub('&#8211;', '–').gsub('&#8212;', '—').strip
    end

    # The pieces of a cell's text that a line must not break, code apart: code
    # may break anywhere, and long names in it have to.
    def words text
      text.gsub(%r{<code.*?</code>}m, ' ').gsub(/<[^>]+>/, '').gsub(/&#?\w+;/, ' ').split(%r{[\s\-–—/_]+}).reject(&:empty?)
    end

    # Names in code that read badly when cut in two, if they are short enough to
    # ask for the room.
    def code_names text
      text.scan(%r{<code.*?</code>}m).flat_map do |code|
        code.gsub(/<[^>]+>/, '').gsub(/&#?\w+;/, '-').split(/[\s|]+/).reject {|it| it.empty? || it.length > MAX_CODE_NAME }
      end
    end

    def parse text
      NUMBER.match plain text
    end

    # The cells of a column, or nil if it is not a column of numbers.
    def numeric_matches texts
      values = texts.reject {|it| EMPTY.include? plain(it).downcase }
      return if values.size < 2
      matches = values.map {|it| parse it }
      matches if matches.all?
    end

    # Space that puts the decimal points of a right-aligned column in line.
    def padding frac, longest
      return '' if longest.zero? || (missing = longest - frac.to_s.length).zero?
      (frac ? '' : PUNCTUATION_SPACE) + (FIGURE_SPACE * missing)
    end

    def align_table node
      body = node.rows[:body] + node.rows[:foot]
      return if body.empty?
      return unless (body + node.rows[:head]).all? {|row| row.all? {|c| (c.colspan || 1) == 1 && (c.rowspan || 1) == 1 } }
      node.columns.each_index do |index|
        cells = body.map {|row| row[index] }.compact
        next if cells.any? {|c| c.style == :asciidoc || c.style == :literal || (c.attr 'halign') != 'left' }
        texts = cells.map {|c| c.text.to_s }
        next unless (matches = numeric_matches texts)
        longest = matches.map {|m| m[:frac].to_s.length }.max
        longest = 0 if longest > MAX_PAD || matches.map {|m| m[:unit].to_s.strip }.uniq.size > 1
        cells.each_with_index do |cell, i|
          cell.set_attr 'halign', 'right'
          next unless longest > 0 && (m = parse texts[i]) && !(pad = padding m[:frac], longest).empty?
          number = m[:frac] ? "#{m[:int]}.#{m[:frac]}" : m[:int]
          padded = texts[i].sub number, number + pad
          cell.define_singleton_method(:text) { padded }
        end
        node.rows[:head].each {|row| row[index]&.set_attr 'halign', 'right' }
      end
    end
  end
end
