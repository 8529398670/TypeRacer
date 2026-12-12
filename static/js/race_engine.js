// The typing state of one race over one passage, with no DOM in it.
//
// The passage is typed one chunk at a time into an ordinary input: a word and
// the space after it, a line of code and its newline, or for languages written
// without spaces (ja, zh) a clause up to its punctuation. The input holds only
// the current chunk. Once its text starts with the whole chunk, the chunk is
// done and leaves the input, and whatever was typed past it stays there as the
// start of the next one. Because the input is a real text field, an input
// method (Japanese, Chinese, Korean, Vietnamese...) works as it does anywhere
// else: nothing is judged while it composes, only what it commits.
//
// A wrong character must be fixed before the race goes on: everything typed
// after the first mistake shows as an error until it is backspaced. Each new
// wrong character counts once toward accuracy, however long it stays.
//
// Speed counts only correct characters: wpm is (correct / 5) per minute, cpm
// is correct per minute. The clock starts at the first keystroke.
const RaceEngine = {
  // Typed look-alikes of what passages hold: smart quotes from a phone
  // keyboard, a no-break space, the dashes some layouts make.
  lookalikes: {
    "‘": "'", "’": "'", "‚": "'", "“": "\"", "”": "\"", "„": "\"",
    " ": " ", " ": " ", " ": " ", "–": "-", "—": "-", "−": "-",
  },
  // Where a chunk ends in a language written without spaces.
  clauseEnd: /[。、，！？；：」』） ]/,

  create( text , options ) {
    const settings = options || {};
    return {
      text: text,
      // "words", "lines" or "clauses": how the passage is cut into chunks.
      chunking: settings.chunking || "words",
      skipIndent: Boolean( settings.skipIndent ),
      done: 0,
      value: "",
      matched: 0,
      wrongShown: 0,
      errors: 0,
      startedAt: null,
      finishedAt: null,
    };
  },

  clean( value ) {
    return value.normalize( "NFC" ).replace( /[‘’‚“”„   –—−]/g , ( c ) => this.lookalikes[ c ] );
  },

  // Where the chunk starting at start ends (exclusive).
  chunkEnd( race , start ) {
    const text = race.text;
    if ( race.chunking === "lines" ) {
      const newline = text.indexOf( "\n" , start );
      return newline === -1 ? text.length : newline + 1;
    }
    if ( race.chunking === "clauses" ) {
      for ( let i = start ; i < text.length ; i++ ) {
        if ( this.clauseEnd.test( text[ i ] ) ) return i + 1;
      }
      return text.length;
    }
    let i = start;
    while ( i < text.length && !/\s/.test( text[ i ] ) ) i++;
    while ( i < text.length && /\s/.test( text[ i ] ) && text[ i ] !== "\n" ) i++;
    if ( i < text.length && text[ i ] === "\n" ) i++;
    return i;
  },

  // Skips the leading spaces of a new line, when the race does.
  skipIndentAt( race ) {
    if ( !race.skipIndent ) return;
    if ( race.done > 0 && race.text[ race.done - 1 ] !== "\n" ) return;
    while ( race.done < race.text.length && race.text[ race.done ] === " " ) race.done++;
  },

  // The input's text changed (and no input method is composing). Answers
  // what the input should now hold: the rest after any finished chunks.
  input( race , raw , now ) {
    if ( race.finishedAt !== null ) return "";
    if ( race.startedAt === null && raw !== "" ) race.startedAt = now;
    let value = this.clean( raw );
    // Finished chunks leave the input; typing past one carries on into the next.
    for ( ;; ) {
      const end = this.chunkEnd( race , race.done );
      const chunk = race.text.slice( race.done , end );
      if ( chunk === "" || !value.startsWith( chunk ) ) break;
      race.done = end;
      value = value.slice( chunk.length );
      this.skipIndentAt( race );
      if ( race.done >= race.text.length ) {
        race.finishedAt = now;
        value = "";
        break;
      }
    }
    const rest = race.text.slice( race.done );
    let matched = 0;
    while ( matched < value.length && matched < rest.length && value[ matched ] === rest[ matched ] ) matched++;
    const wrong = value.length - matched;
    if ( wrong > race.wrongShown ) race.errors += wrong - race.wrongShown;
    race.wrongShown = wrong;
    race.matched = matched;
    race.value = value;
    return value;
  },

  // What Tab and Enter type in a code race: the run of spaces the passage
  // expects next, or the newline. Answers the input's new text, or null when
  // the key should do nothing.
  typeWhitespace( race , key ) {
    const at = race.done + race.value.length;
    if ( race.matched !== race.value.length ) return null;
    if ( key === "Enter" ) return race.text[ at ] === "\n" ? race.value + "\n" : null;
    let end = at;
    while ( race.text[ end ] === " " ) end++;
    return end > at ? race.value + race.text.slice( at , end ) : null;
  },

  correct( race ) {
    return race.done + race.matched;
  },

  progress( race ) {
    return race.text.length === 0 ? 1 : this.correct( race ) / race.text.length;
  },

  elapsed( race , now ) {
    if ( race.startedAt === null ) return 0;
    return ( race.finishedAt !== null ? race.finishedAt : now ) - race.startedAt;
  },

  cpm( race , now ) {
    const minutes = this.elapsed( race , now ) / 60000;
    return minutes > 0 ? this.correct( race ) / minutes : 0;
  },

  wpm( race , now ) {
    return this.cpm( race , now ) / 5;
  },

  accuracy( race ) {
    const typed = this.correct( race ) + race.errors;
    return typed === 0 ? 100 : 100 * this.correct( race ) / typed;
  },

  finished( race ) {
    return race.finishedAt !== null;
  },
};
