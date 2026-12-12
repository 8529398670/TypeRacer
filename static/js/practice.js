// The Practice screen: race alone against the clock in any language.
//
// Pick a language and a length, press Start, and after a three-second count
// the input opens. The passage shows what is done, what is wrong and where the
// cursor is; the track and the numbers under it follow along. At the end the
// result is saved (History lists it) and compared with your best.
//
// The typing rules live in race_engine.js and the track in race_track.js;
// this file only connects them to the page.
const Practice = {
  me: null,
  lang: null,
  passage: null,
  race: null,
  // "idle" (passage showing), "counting", "running" or "finished".
  phase: "idle",
  timers: [],
  ticker: null,
  composing: false,
  storageKey: "race-lang",
  lengthKey: "race-length",
  indentKey: "race-skip-indent",

  async init( me ) {
    this.me = me;
    Dom.show( Dom.get( "practice-panel" ) , true );
    await this.fillLanguages();
    const length = Dom.get( "race-length" );
    length.value = localStorage.getItem( this.lengthKey ) || "";
    const indent = Dom.get( "race-skip-indent" );
    indent.checked = localStorage.getItem( this.indentKey ) !== "off";

    Dom.get( "race-lang" ).addEventListener( "change" , ( event ) => {
      localStorage.setItem( this.storageKey , event.target.value );
      this.choose( event.target.value );
    } );
    length.addEventListener( "change" , ( event ) => {
      localStorage.setItem( this.lengthKey , event.target.value );
      this.next();
    } );
    indent.addEventListener( "change" , ( event ) => {
      localStorage.setItem( this.indentKey , event.target.checked ? "on" : "off" );
      this.reset();
    } );
    Dom.onPress( Dom.get( "race-start" ) , () => this.start() );
    Dom.onPress( Dom.get( "race-new" ) , () => this.next() );
    Dom.onPress( Dom.get( "race-restart" ) , () => this.restart() );
    Dom.onPress( Dom.get( "race-again" ) , () => this.restart() );
    Dom.onPress( Dom.get( "race-next" ) , () => this.next( true ) );

    const input = Dom.get( "race-input" );
    input.addEventListener( "compositionstart" , () => { this.composing = true; } );
    input.addEventListener( "compositionend" , () => {
      this.composing = false;
      this.onInput();
    } );
    input.addEventListener( "input" , ( event ) => {
      if ( this.composing || event.isComposing ) return;
      this.onInput();
    } );
    input.addEventListener( "keydown" , ( event ) => this.onKey( event ) );
    // A race is typed, not pasted.
    [ "paste" , "drop" ].forEach( ( name ) => input.addEventListener( name , ( event ) => event.preventDefault() ) );
    // A click anywhere on the passage puts the keyboard back in the race.
    Dom.get( "race-passage" ).addEventListener( "click" , () => {
      if ( this.phase === "running" ) input.focus();
    } );
    // Leaving the screen stops a race rather than leaving its clock running.
    window.addEventListener( "nav" , () => {
      if ( Nav.current() !== "practice" && ( this.phase === "running" || this.phase === "counting" ) ) this.reset();
    } );

    const saved = localStorage.getItem( this.storageKey );
    const langs = await Passages.languages();
    const first = langs.find( ( lang ) => lang.id === saved ) || langs[ 0 ];
    Dom.get( "race-lang" ).value = first.id;
    await this.choose( first.id );
  },

  async fillLanguages() {
    const select = Dom.get( "race-lang" );
    const langs = await Passages.languages();
    const group = ( kind , key ) => Dom.el( "optgroup" , {
      attrs: { label: I18n.get( key ) },
      children: langs.filter( ( lang ) => lang.kind === kind ).map( ( lang ) => Dom.el( "option" , {
        text: lang.name,
        attrs: { value: lang.id },
      } ) ),
    } );
    Dom.swap( select , group( "text" , "race.group_text" ) , group( "code" , "race.group_code" ) );
  },

  async choose( id ) {
    this.lang = await Passages.language( id );
    Dom.show( Dom.get( "race-skip-indent-field" ) , this.lang.kind === "code" );
    await this.next();
  },

  // A new passage in the chosen language. startNow skips straight into the
  // countdown (the results card's Next race).
  async next( startNow ) {
    if ( !this.lang ) return;
    const previous = this.passage ? this.passage.id : "";
    try {
      this.passage = await Passages.pick( this.lang , Dom.get( "race-length" ).value , previous );
    } catch ( error ) {
      App.showError( error.message );
      return;
    }
    this.reset();
    if ( startNow ) this.start();
  },

  restart() {
    this.reset();
    this.start();
  },

  stopTimers() {
    this.timers.forEach( ( timer ) => clearTimeout( timer ) );
    this.timers = [];
    if ( this.ticker ) clearInterval( this.ticker );
    this.ticker = null;
  },

  // Back to the passage, not yet started.
  reset() {
    this.stopTimers();
    this.phase = "idle";
    this.race = RaceEngine.create( this.passage ? this.passage.text : "" , {
      chunking: this.lang.kind === "code" ? "lines" : ( this.lang.chunking || "words" ),
      skipIndent: this.lang.kind === "code" && Dom.get( "race-skip-indent" ).checked,
    } );
    RaceEngine.skipIndentAt( this.race );
    const input = Dom.get( "race-input" );
    input.value = "";
    input.disabled = true;
    input.setAttribute( "lang" , this.lang.kind === "code" ? "en" : this.lang.id );
    input.setAttribute( "dir" , this.lang.dir );
    Dom.show( Dom.get( "race-results" ) , false );
    Dom.show( Dom.get( "race-start" ) , true );
    Dom.show( Dom.get( "race-restart" ) , false );
    this.status( I18n.get( "race.ready" ) );
    this.render();
  },

  start() {
    if ( this.phase === "counting" || this.phase === "running" ) return;
    if ( this.phase === "finished" ) this.reset();
    this.phase = "counting";
    Dom.show( Dom.get( "race-start" ) , false );
    Dom.show( Dom.get( "race-restart" ) , true );
    Dom.show( Dom.get( "race-results" ) , false );
    const count = ( n ) => {
      if ( n === 0 ) return this.go();
      this.status( String( n ) , "race-status-count" );
      this.timers.push( setTimeout( () => count( n - 1 ) , 1000 ) );
    };
    count( 3 );
  },

  go() {
    this.phase = "running";
    this.status( I18n.get( "race.go" ) , "race-status-go" );
    const input = Dom.get( "race-input" );
    input.disabled = false;
    input.focus();
    this.ticker = setInterval( () => this.renderNumbers() , 250 );
  },

  // raw is the input's text, or what a key typed into it: a text input drops
  // a newline put in its value, so Enter's text comes here directly.
  onInput( raw ) {
    if ( this.phase !== "running" ) return;
    const input = Dom.get( "race-input" );
    const left = RaceEngine.input( this.race , raw === undefined ? input.value : raw , performance.now() );
    if ( input.value !== left ) input.value = left;
    this.render();
    if ( RaceEngine.finished( this.race ) ) this.finish();
  },

  onKey( event ) {
    if ( event.key === "Escape" ) {
      event.preventDefault();
      this.restart();
      return;
    }
    if ( this.phase !== "running" || this.lang.kind !== "code" || this.composing ) return;
    if ( event.key !== "Enter" && event.key !== "Tab" ) return;
    // Tab never leaves the race; Enter types the newline the input cannot hold.
    event.preventDefault();
    const typed = RaceEngine.typeWhitespace( this.race , event.key );
    if ( typed === null ) {
      if ( event.key === "Enter" ) this.wrongKey( "\n" );
      return;
    }
    this.onInput( typed );
  },

  // Enter where no newline belongs: a mistake like any other key.
  wrongKey( character ) {
    const input = Dom.get( "race-input" );
    input.value = input.value + ( character === "\n" ? "↵" : character );
    this.onInput();
  },

  status( text , tone ) {
    const element = Dom.get( "race-status" );
    element.className = "race-status" + ( tone ? " " + tone : "" );
    Dom.text( element , text );
  },

  // The passage, cut where the race has reached: done, the wrong stretch,
  // the cursor, and the rest. Built aside and swapped in at once.
  render() {
    const race = this.race;
    const text = race.text;
    const correct = RaceEngine.correct( race );
    const wrongEnd = Math.min( text.length , race.done + race.value.length );
    const visible = ( part ) => part.replace( /\n/g , "↵\n" );
    const pieces = [ Dom.el( "span" , { class: "race-done" , text: text.slice( 0 , correct ) } ) ];
    if ( wrongEnd > correct ) pieces.push( Dom.el( "span" , { class: "race-wrong" , text: visible( text.slice( correct , wrongEnd ) ) } ) );
    const at = Math.max( correct , wrongEnd );
    if ( at < text.length ) {
      const next = text[ at ];
      pieces.push( Dom.el( "span" , { class: "race-cursor" , text: next === "\n" ? "↵\n" : next } ) );
      pieces.push( Dom.el( "span" , { class: "race-rest" , text: text.slice( at + 1 ) } ) );
    }
    const passage = Dom.get( "race-passage" );
    passage.setAttribute( "dir" , this.lang.dir );
    passage.setAttribute( "lang" , this.lang.kind === "code" ? "en" : this.lang.id );
    passage.classList.toggle( "race-code" , this.lang.kind === "code" );
    Dom.swap( passage , ...pieces );
    Dom.get( "race-input" ).classList.toggle( "is-invalid" , race.matched < race.value.length );
    this.renderNumbers();
  },

  speedText( wpm , cpm ) {
    const cpmLang = this.lang.unit === "cpm";
    const value = Math.round( cpmLang ? cpm : wpm );
    return I18n.get( cpmLang ? "race.speed_cpm" : "race.speed_wpm" ).replace( "{n}" , String( value ) );
  },

  renderNumbers() {
    const race = this.race;
    const now = performance.now();
    const speed = this.speedText( RaceEngine.wpm( race , now ) , RaceEngine.cpm( race , now ) );
    Dom.text( Dom.get( "race-speed" ) , speed );
    Dom.text( Dom.get( "race-accuracy" ) , I18n.get( "race.accuracy_value" ).replace( "{n}" , String( Math.round( RaceEngine.accuracy( race ) ) ) ) );
    Dom.text( Dom.get( "race-time" ) , this.clock( RaceEngine.elapsed( race , now ) ) );
    RaceTrack.draw( Dom.get( "race-track" ) , [ {
      id: "me",
      name: this.me.display_name || I18n.get( "race.you" ),
      progress: RaceEngine.progress( race ),
      speed: race.startedAt === null ? "" : speed,
      me: true,
    } ] );
  },

  clock( ms ) {
    const seconds = Math.floor( ms / 1000 );
    return Math.floor( seconds / 60 ) + ":" + String( seconds % 60 ).padStart( 2 , "0" );
  },

  async finish() {
    this.stopTimers();
    this.phase = "finished";
    const race = this.race;
    const input = Dom.get( "race-input" );
    input.disabled = true;
    input.blur();
    this.status( I18n.get( "race.finished" ) , "race-status-go" );
    this.renderNumbers();
    Dom.show( Dom.get( "race-restart" ) , false );

    const elapsed = RaceEngine.elapsed( race , race.finishedAt );
    const wpm = RaceEngine.wpm( race , race.finishedAt );
    const cpm = RaceEngine.cpm( race , race.finishedAt );
    Dom.text( Dom.get( "race-result-speed" ) , this.speedText( wpm , cpm ) );
    Dom.text( Dom.get( "race-result-accuracy" ) , I18n.get( "race.accuracy_value" ).replace( "{n}" , ( Math.round( RaceEngine.accuracy( race ) * 10 ) / 10 ).toString() ) );
    Dom.text( Dom.get( "race-result-time" ) , this.clock( elapsed ) );
    Dom.text( Dom.get( "race-result-errors" ) , String( race.errors ) );
    Dom.text( Dom.get( "race-result-best" ) , "" );
    Dom.show( Dom.get( "race-results" ) , true );
    Dom.reveal( Dom.get( "race-results" ) );
    Dom.get( "race-next" ).focus( { preventScroll: true } );

    // A view link reads, it does not save.
    if ( document.documentElement.hasAttribute( "data-view-only" ) ) return;
    if ( elapsed < 1000 ) return;
    try {
      const before = await Api.raceStats();
      const row = before.languages.find( ( each ) => each.lang === this.lang.id );
      await Api.recordRace( {
        kind: this.lang.kind,
        lang: this.lang.id,
        passage_id: this.passage.id,
        chars: race.text.length,
        errors: race.errors,
        duration_ms: Math.round( elapsed ),
      } );
      const cpmLang = this.lang.unit === "cpm";
      const now = cpmLang ? cpm : wpm;
      const best = row ? ( cpmLang ? row.best_cpm : row.best_wpm ) : 0;
      const line = !row ? I18n.get( "race.first_result" )
        : now > best ? I18n.get( "race.new_best" )
        : I18n.get( "race.your_best" ).replace( "{speed}" , this.speedText( row.best_wpm , row.best_cpm ) );
      Dom.text( Dom.get( "race-result-best" ) , line );
    } catch ( error ) {
      App.showError( error.message );
    }
  },
};
