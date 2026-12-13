// The passages people race on: static content under /passages/, never the
// server's business. index.json lists the languages; each language has one
// file of passages, fetched the first time it is picked and kept for the page.
//
// Length is worked out from the text rather than stored, so a new passage
// needs nothing but its text. Dense scripts (ja, zh, ko: unit "cpm") pack about
// three times as much into a character, so their thresholds are lower.
const Passages = {
  index: null,
  files: {},
  limits: {
    wpm: { short: 150 , medium: 300 },
    cpm: { short: 50 , medium: 100 },
  },

  async languages() {
    if ( !this.index ) this.index = await this.fetchJson( "/passages/index.json" );
    return this.index.languages;
  },

  async language( id ) {
    const all = await this.languages();
    return all.find( ( lang ) => lang.id === id ) || null;
  },

  async list( lang ) {
    if ( !this.files[ lang.id ] ) {
      const file = await this.fetchJson( "/passages/" + lang.kind + "/" + encodeURIComponent( lang.id ) + ".json" );
      this.files[ lang.id ] = file.passages.map( ( passage ) => ( {
        id: passage.id,
        text: passage.text.normalize( "NFC" ),
      } ) );
    }
    return this.files[ lang.id ];
  },

  lengthOf( lang , passage ) {
    const limit = this.limits[ lang.unit ] || this.limits.wpm;
    const size = passage.text.length;
    if ( size <= limit.short ) return "short";
    if ( size <= limit.medium ) return "medium";
    return "long";
  },

  // A random passage of the wanted length ("" is any), other than the one
  // just raced when there is a choice.
  async pick( lang , length , notId ) {
    const all = await this.list( lang );
    let fits = length ? all.filter( ( passage ) => this.lengthOf( lang , passage ) === length ) : all;
    if ( fits.length === 0 ) fits = all;
    const fresh = fits.length > 1 ? fits.filter( ( passage ) => passage.id !== notId ) : fits;
    return fresh[ Math.floor( Math.random() * fresh.length ) ];
  },

  // Fill a <select> with every language, spoken and programming in their
  // own groups.
  async fillSelect( select ) {
    const langs = await this.languages();
    const group = ( kind , key ) => Dom.el( "optgroup" , {
      attrs: { label: I18n.get( key ) },
      children: langs.filter( ( lang ) => lang.kind === kind ).map( ( lang ) => Dom.el( "option" , {
        text: lang.name,
        attrs: { value: lang.id },
      } ) ),
    } );
    Dom.swap( select , group( "text" , "race.group_text" ) , group( "code" , "race.group_code" ) );
  },

  async fetchJson( path ) {
    const response = await fetch( path , { credentials: "same-origin" } );
    if ( !response.ok ) throw new Error( I18n.get( "race.passages_failed" ) );
    return response.json();
  },
};
