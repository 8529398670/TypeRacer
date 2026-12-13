// The Race screen: race other people and bots on the same passage.
//
// /play/race is the lobby: open a room, join one by its code, or pick one from
// the list. /play/race/<code> is a room; that link is what people share.
//
// The server owns the race (app/routes/rooms.py): the passage, the start time,
// everyone's progress, and the bots, whose whole race arrives as a plan the
// page moves along, so every screen shows them alike. A stream sends the room
// whenever it changes; this page reports its own progress a few times a second
// and draws the rest. Times are lined up with the server's clock (offset).
const Race = {
  me: null,
  myKey: "",
  box: null,
  code: "",
  room: null,
  text: "",
  lang: null,
  // The passage and round the box was loaded with.
  loaded: "",
  offset: 0,
  stream: null,
  ticker: null,
  sender: null,
  sending: false,
  sent: { chars: -1 , errors: -1 },
  result: null,
  indentKey: "race-skip-indent",
  lengthKey: "room-length",
  langKey: "room-lang",

  async init( me ) {
    this.me = me;
    this.myKey = "u" + me.id;
    Dom.show( Dom.get( "room-panel" ) , true );
    await Promise.all( [
      Passages.fillSelect( Dom.get( "room-new-lang" ) ),
      Passages.fillSelect( Dom.get( "room-lang" ) ),
    ] );
    const langs = await Passages.languages();
    const saved = localStorage.getItem( this.langKey ) || localStorage.getItem( "race-lang" );
    Dom.get( "room-new-lang" ).value = ( langs.find( ( lang ) => lang.id === saved ) || langs[ 0 ] ).id;
    Dom.get( "room-new-length" ).value = localStorage.getItem( this.lengthKey ) || "";
    const indent = Dom.get( "room-skip-indent" );
    indent.checked = localStorage.getItem( this.indentKey ) !== "off";
    indent.addEventListener( "change" , () => {
      localStorage.setItem( this.indentKey , indent.checked ? "on" : "off" );
      // Only between races: mid-race it would throw away what is typed.
      if ( this.room && !this.racing() ) this.loadPassage();
    } );

    this.box = TypingBox.attach( {
      passage: Dom.get( "room-passage" ),
      input: Dom.get( "room-input" ),
      onChange: () => this.renderNumbers(),
      onFinish: () => this.send(),
    } );

    Dom.get( "room-create-form" ).addEventListener( "submit" , ( event ) => {
      event.preventDefault();
      this.create( event.submitter );
    } );
    Dom.get( "room-join-form" ).addEventListener( "submit" , ( event ) => {
      event.preventDefault();
      const code = Dom.get( "room-code" ).value.trim().toLowerCase();
      if ( /^[a-z0-9]{6}$/.test( code ) ) Nav.go( "/play/race/" + code );
      else Dom.fieldError( Dom.get( "room-code" ) , I18n.get( "room.code_invalid" ) );
    } );
    Dom.onPress( Dom.get( "room-copy" ) , () => this.copyLink() );
    Dom.onPress( Dom.get( "room-leave" ) , () => this.leave() );
    Dom.onPress( Dom.get( "room-start" ) , () => this.start() );
    Dom.onPress( Dom.get( "room-add-bot" ) , () => this.addBot() );
    Dom.get( "room-lang" ).addEventListener( "change" , () => this.changeOptions() );
    Dom.get( "room-length" ).addEventListener( "change" , () => this.changeOptions() );

    window.addEventListener( "nav" , () => this.route() );
  },

  // Which part of the screen the address asks for.
  route() {
    if ( Nav.current() !== "race" ) {
      this.disconnect();
      return;
    }
    const match = /^\/play\/race\/([a-z0-9]{6})\/?$/.exec( window.location.pathname );
    if ( match ) {
      if ( match[ 1 ] !== this.code || !this.stream ) this.enter( match[ 1 ] );
      return;
    }
    this.showLobby();
  },

  // -- the lobby -------------------------------------------------------------

  showLobby() {
    this.disconnect();
    this.code = "";
    this.room = null;
    Dom.show( Dom.get( "room-view" ) , false );
    Dom.show( Dom.get( "room-lobby" ) , true );
    this.loadList();
  },

  async loadList() {
    await Pager.load( "room-list-table" , "rooms" , ( offset ) => Api.rooms( offset ) , ( room ) => this.renderListRow( room ) );
  },

  renderListRow( room ) {
    const lang = this.langOf( room.lang );
    const join = Dom.el( "a" , {
      class: "btn btn-sm btn-primary",
      attrs: { href: "/play/race/" + room.id },
      text: I18n.get( "room.join_button" ),
    } );
    const racers = I18n.get( "room.racers_count" ).replace( "{people}" , String( room.people ) ).replace( "{bots}" , String( room.bots ) );
    Dom.get( "room-list" ).appendChild( Dom.el( "tr" , {
      attrs: { "data-key": room.id },
      children: [
        Dom.el( "td" , { text: room.host } ),
        Dom.el( "td" , { text: lang.name + ( room.length ? " · " + I18n.get( "race.length_" + room.length ) : "" ) } ),
        Dom.el( "td" , { text: racers } ),
        Dom.el( "td" , { class: "text-end" , children: [ Dom.rowActions( room.host , [ join ] ) ] } ),
      ],
    } ) );
  },

  async create( button ) {
    const lang = Dom.get( "room-new-lang" ).value;
    const length = Dom.get( "room-new-length" ).value;
    localStorage.setItem( this.langKey , lang );
    localStorage.setItem( this.lengthKey , length );
    await Dom.busy( button , async () => {
      try {
        const room = await Api.createRoom( { lang: lang , length: length } );
        Nav.go( "/play/race/" + room.id );
      } catch ( error ) {
        App.showError( error.message );
      }
    } );
  },

  // -- a room ----------------------------------------------------------------

  async enter( code ) {
    this.disconnect();
    this.code = code;
    this.loaded = "";
    this.result = null;
    Dom.show( Dom.get( "room-lobby" ) , false );
    Dom.show( Dom.get( "room-view" ) , true );
    Dom.show( Dom.get( "room-results" ) , false );
    Dom.text( Dom.get( "room-title" ) , I18n.get( "room.title" ).replace( "{code}" , code.toUpperCase() ) );
    let room;
    try {
      // A view link only watches.
      room = document.documentElement.hasAttribute( "data-view-only" ) ? await Api.room( code ) : await Api.joinRoom( code );
    } catch ( error ) {
      if ( this.code !== code ) return;
      App.showError( error.message === "no such room" ? I18n.get( "room.gone" ) : error.message );
      Nav.go( "/play/race" );
      return;
    }
    if ( this.code !== code ) return;
    await this.apply( room );
    this.connect();
    if ( !this.ticker ) this.ticker = setInterval( () => this.tick() , 200 );
  },

  connect() {
    const code = this.code;
    const stream = new EventSource( "/api/rooms/" + encodeURIComponent( code ) + "/stream" );
    this.stream = stream;
    stream.addEventListener( "room" , ( event ) => {
      if ( this.stream === stream ) this.apply( JSON.parse( event.data ) );
    } );
    stream.addEventListener( "gone" , () => this.gone() );
    // The server ending it for good (the room closed while we were away) ends
    // it here too; anything else, EventSource retries by itself.
    stream.addEventListener( "error" , async () => {
      if ( this.stream !== stream || stream.readyState !== EventSource.CLOSED ) return;
      try {
        await Api.room( code );
        if ( this.stream === stream ) this.connect();
      } catch ( error ) {
        if ( this.stream === stream ) this.gone();
      }
    } );
  },

  disconnect() {
    if ( this.stream ) this.stream.close();
    this.stream = null;
    if ( this.ticker ) clearInterval( this.ticker );
    this.ticker = null;
    this.stopSender();
    if ( this.box && this.box.isOpen ) this.box.close();
  },

  gone() {
    if ( !this.code ) return;
    Dom.toast( I18n.get( "room.gone" ) , "error" );
    Nav.go( "/play/race" );
  },

  // The room as the server sent it. Stream events leave the text out: when
  // the passage changes, the room is fetched whole.
  async apply( room ) {
    if ( room.id !== this.code ) return;
    this.offset = room.server_now - Date.now();
    const passageKey = room.passage_id + "#" + room.round;
    if ( room.text === "" && passageKey !== this.loaded ) {
      if ( this.fetching === passageKey ) return;
      this.fetching = passageKey;
      try {
        room = await Api.room( this.code );
      } catch ( error ) {
        this.fetching = "";
        return;
      }
      this.fetching = "";
      if ( room.id !== this.code ) return;
    }
    if ( room.text !== "" ) this.text = room.text;
    const previous = this.room;
    this.room = room;
    this.lang = await Passages.language( room.lang );
    if ( passageKey !== this.loaded ) {
      this.result = null;
      this.loadPassage();
    }
    this.renderRoom( previous );
    if ( room.state === "finished" ) this.finished();
    this.tick();
  },

  loadPassage() {
    const room = this.room;
    this.loaded = room.passage_id + "#" + room.round;
    this.sent = { chars: -1 , errors: -1 };
    this.box.load( this.lang , this.text , Dom.get( "room-skip-indent" ).checked );
    Dom.show( Dom.get( "room-skip-indent-field" ) , this.lang.kind === "code" );
    Dom.show( Dom.get( "room-results" ) , false );
    this.renderNumbers();
  },

  mine() {
    return this.room ? this.room.racers.find( ( racer ) => racer.key === this.myKey ) || null : null;
  },

  isHost() {
    return this.room !== null && this.room.host_key === this.myKey;
  },

  racing() {
    return this.room !== null && ( this.room.state === "countdown" || this.room.state === "racing" );
  },

  serverNow() {
    return Date.now() + this.offset;
  },

  // -- drawing the room ------------------------------------------------------

  renderRoom() {
    const room = this.room;
    const host = this.isHost();
    const between = !this.racing();
    Dom.show( Dom.get( "room-host" ) , host );
    Dom.show( Dom.get( "room-guest-note" ) , !host );
    const hostRacer = room.racers.find( ( racer ) => racer.key === room.host_key );
    Dom.text( Dom.get( "room-guest-note" ) , I18n.get( "room.guest_note" ).replace( "{host}" , hostRacer ? hostRacer.name : "" ) );
    [ "room-lang" , "room-length" ].forEach( ( id ) => { Dom.get( id ).disabled = !between; } );
    if ( document.activeElement !== Dom.get( "room-lang" ) ) Dom.get( "room-lang" ).value = room.lang;
    if ( document.activeElement !== Dom.get( "room-length" ) ) Dom.get( "room-length" ).value = room.length;
    Dom.get( "room-add-bot" ).disabled = room.racers.length >= 8;

    const start = Dom.get( "room-start" );
    Dom.show( start , host && between && Boolean( this.mine() ) );
    Dom.text( start , I18n.get( room.round > 0 ? "room.again_button" : "room.start_button" ) );

    const chips = room.racers.map( ( racer ) => this.chip( racer , host && between ) );
    Dom.swap( Dom.get( "room-racers" ) , ...chips );
  },

  chip( racer , mayRemove ) {
    const children = [];
    if ( racer.key === this.room.host_key ) children.push( Dom.el( "i" , { class: "bi bi-star-fill text-warning" , attrs: { "aria-hidden": "true" , title: I18n.get( "room.host" ) } } ) );
    if ( racer.bot ) children.push( Dom.el( "i" , { class: "bi bi-robot" , attrs: { "aria-hidden": "true" } } ) );
    children.push( Dom.el( "span" , { text: this.nameOf( racer ) } ) );
    if ( racer.waiting ) children.push( Dom.el( "span" , { class: "badge text-bg-secondary" , text: I18n.get( "room.waiting" ) } ) );
    if ( racer.bot && mayRemove ) {
      const label = I18n.get( "room.remove_bot" ).replace( "{name}" , this.nameOf( racer ) );
      const remove = Dom.el( "button" , {
        class: "btn btn-sm btn-link p-0 ms-1 text-body-secondary",
        attrs: { type: "button" , "aria-label": label , title: label },
        children: [ Dom.el( "i" , { class: "bi bi-x-lg" , attrs: { "aria-hidden": "true" } } ) ],
      } );
      Dom.onPress( remove , () => this.removeBot( racer ) );
      children.push( remove );
    }
    return Dom.el( "li" , {
      class: "room-chip" + ( racer.key === this.myKey ? " room-chip-me" : "" ),
      attrs: { "data-key": racer.key },
      children: children,
    } );
  },

  nameOf( racer ) {
    if ( racer.bot ) return I18n.get( "room.bot_name" ).replace( "{level}" , I18n.get( "room.bot_" + racer.bot ) ).replace( "{n}" , racer.key.slice( 1 ) );
    if ( racer.key === this.myKey ) return I18n.get( "room.you" ).replace( "{name}" , racer.name );
    return racer.name;
  },

  // Everyone's place on the track, the countdown and the clock: five times a
  // second while a room is open, so bots and the countdown move smoothly
  // between the server's messages.
  tick() {
    const room = this.room;
    if ( !room || !this.lang ) return;
    const now = this.serverNow();
    const mine = this.mine();
    const inRace = mine && !mine.waiting;
    if ( room.state === "countdown" || room.state === "racing" ) {
      const left = room.start_at - now;
      if ( left > 0 ) {
        this.status( String( Math.ceil( left / 1000 ) ) , "race-status-count" );
      } else if ( inRace && !this.box.isOpen && !RaceEngine.finished( this.box.race ) && now < room.ends_at ) {
        this.box.open();
        this.startSender();
        this.status( I18n.get( "race.go" ) , "race-status-go" );
      } else if ( !inRace ) {
        this.status( I18n.get( mine ? "room.next_race" : "room.watching" ) );
      } else if ( now >= room.ends_at && this.box.isOpen ) {
        this.box.close();
        this.status( I18n.get( "room.time_up" ) );
      }
    } else if ( room.state === "lobby" ) {
      const hostRacer = room.racers.find( ( racer ) => racer.key === room.host_key );
      this.status( this.isHost() ? I18n.get( "room.press_start" ) : I18n.get( "room.wait_host" ).replace( "{host}" , hostRacer ? hostRacer.name : "" ) );
    }
    this.renderTrack( now );
    this.renderNumbers();
    // Bots go on finishing after the people are done.
    if ( room.state === "finished" || this.result ) this.renderResults();
  },

  // How far a racer is, as of now: a bot from its plan, this page from its
  // own typing, anyone else from what they last reported.
  charsOf( racer , now ) {
    const room = this.room;
    if ( racer.key === this.myKey && this.box.race ) return RaceEngine.correct( this.box.race );
    if ( racer.bot && racer.plan.length && room.start_at !== null ) return this.planAt( racer.plan , now - room.start_at );
    return racer.chars;
  },

  planAt( plan , elapsed ) {
    if ( elapsed >= plan[ plan.length - 1 ][ 0 ] ) return plan[ plan.length - 1 ][ 1 ];
    for ( let i = 1 ; i < plan.length ; i++ ) {
      const [ t0 , c0 ] = plan[ i - 1 ];
      const [ t1 , c1 ] = plan[ i ];
      if ( elapsed >= t0 && elapsed < t1 ) return t1 > t0 ? c0 + Math.floor( ( c1 - c0 ) * ( elapsed - t0 ) / ( t1 - t0 ) ) : c1;
    }
    return 0;
  },

  renderTrack( now ) {
    const room = this.room;
    const total = room.passage_chars || 1;
    const started = room.start_at !== null && now >= room.start_at && room.state !== "lobby";
    const racers = room.racers.filter( ( racer ) => !racer.waiting ).map( ( racer ) => {
      const chars = started ? this.charsOf( racer , now ) : 0;
      const done = this.finishOf( racer , now );
      const elapsed = done !== null ? done : now - room.start_at;
      return {
        id: racer.key,
        name: this.nameOf( racer ),
        progress: chars / total,
        speed: started && elapsed > 0 ? this.speedText( chars / ( elapsed / 60000 ) ) : "",
        me: racer.key === this.myKey,
      };
    } );
    RaceTrack.draw( Dom.get( "room-track" ) , racers );
  },

  // When a racer finished, in ms after the start, or null.
  finishOf( racer , now ) {
    if ( racer.finished_ms !== null ) return racer.finished_ms;
    if ( racer.bot && racer.plan.length && this.room.start_at !== null ) {
      const end = racer.plan[ racer.plan.length - 1 ][ 0 ];
      return now - this.room.start_at >= end ? end : null;
    }
    return null;
  },

  speedText( cpm ) {
    const cpmLang = this.lang.unit === "cpm";
    const value = Math.round( cpmLang ? cpm : cpm / 5 );
    return I18n.get( cpmLang ? "race.speed_cpm" : "race.speed_wpm" ).replace( "{n}" , String( value ) );
  },

  renderNumbers() {
    const race = this.box.race;
    if ( !race || !this.lang ) return;
    const now = performance.now();
    Dom.text( Dom.get( "room-speed" ) , this.speedText( RaceEngine.cpm( race , now ) ) );
    Dom.text( Dom.get( "room-accuracy" ) , I18n.get( "race.accuracy_value" ).replace( "{n}" , String( Math.round( RaceEngine.accuracy( race ) ) ) ) );
    Dom.text( Dom.get( "room-time" ) , this.clock( RaceEngine.elapsed( race , now ) ) );
  },

  clock( ms ) {
    const seconds = Math.floor( ms / 1000 );
    return Math.floor( seconds / 60 ) + ":" + String( seconds % 60 ).padStart( 2 , "0" );
  },

  status( text , tone ) {
    const element = Dom.get( "room-status" );
    const name = "race-status" + ( tone ? " " + tone : "" );
    if ( element.className !== name ) element.className = name;
    Dom.text( element , text );
  },

  // -- reporting progress ----------------------------------------------------

  startSender() {
    if ( !this.sender ) this.sender = setInterval( () => this.send() , 300 );
  },

  stopSender() {
    if ( this.sender ) clearInterval( this.sender );
    this.sender = null;
  },

  // Tells the server how far this page has got, when that changed. The last
  // one (the passage done) stores the race.
  async send() {
    const race = this.box.race;
    if ( !race || this.sending || !this.code ) return;
    const chars = RaceEngine.correct( race );
    if ( chars === this.sent.chars && race.errors === this.sent.errors ) return;
    const code = this.code;
    const loaded = this.loaded;
    this.sending = true;
    try {
      const answer = await Api.roomProgress( code , { chars: chars , errors: race.errors } );
      this.sent = { chars: chars , errors: race.errors };
      if ( answer.finished && this.loaded === loaded ) {
        this.result = answer.result;
        this.stopSender();
        this.status( I18n.get( "race.finished" ) , "race-status-go" );
      }
    } catch ( error ) {
      // A race that ended (time up, the host left) refuses: stop reporting.
      this.stopSender();
      if ( error.message !== "no race is on for you" ) App.showError( error.message );
    } finally {
      this.sending = false;
    }
    // Finished while that call was out: send the finish now.
    if ( RaceEngine.finished( race ) && this.result === null && this.loaded === loaded ) this.send();
  },

  // -- the end of a race -----------------------------------------------------

  finished() {
    if ( this.box.isOpen ) this.box.close();
    if ( !this.result ) this.stopSender();
    this.status( I18n.get( "room.race_over" ) , "race-status-go" );
    this.renderResults();
  },

  renderResults() {
    const room = this.room;
    const now = this.serverNow();
    const total = room.passage_chars || 1;
    const rows = room.racers.filter( ( racer ) => !racer.waiting ).map( ( racer ) => ( {
      racer: racer,
      done: this.finishOf( racer , now ),
      chars: this.charsOf( racer , now ),
    } ) );
    rows.sort( ( a , b ) => {
      if ( a.done !== null && b.done !== null ) return a.done - b.done;
      if ( a.done !== null ) return -1;
      if ( b.done !== null ) return 1;
      return b.chars - a.chars;
    } );
    const body = rows.map( ( row , index ) => {
      const racer = row.racer;
      const finished = row.done !== null;
      const speed = finished ? this.speedText( total / ( row.done / 60000 ) ) : I18n.get( "room.not_finished" ).replace( "{n}" , String( Math.round( 100 * row.chars / total ) ) );
      return Dom.el( "tr" , {
        class: racer.key === this.myKey ? "table-active" : "",
        attrs: { "data-key": racer.key },
        children: [
          Dom.el( "td" , { text: finished ? String( index + 1 ) : "" } ),
          Dom.el( "td" , { text: this.nameOf( racer ) } ),
          Dom.el( "td" , { class: "text-nowrap" , text: speed } ),
          Dom.el( "td" , { class: "text-nowrap" , text: I18n.get( "race.accuracy_value" ).replace( "{n}" , String( Math.round( racer.accuracy * 10 ) / 10 ) ) } ),
          Dom.el( "td" , { class: "text-nowrap" , text: finished ? this.clock( row.done ) : "" } ),
        ],
      } );
    } );
    Dom.swap( Dom.get( "room-results-body" ) , ...body );
    const place = rows.findIndex( ( row ) => row.racer.key === this.myKey && row.done !== null );
    const line = place >= 0
      ? I18n.get( "room.your_place" ).replace( "{place}" , String( place + 1 ) ).replace( "{count}" , String( rows.length ) )
      : "";
    Dom.text( Dom.get( "room-result-line" ) , line );
    const card = Dom.get( "room-results" );
    if ( card.hidden ) {
      Dom.show( card , true );
      Dom.reveal( card );
    }
  },

  // -- what people do in a room -------------------------------------------------

  // Not undoable: the room is everyone's, live, and the start is a moment.
  async start() {
    try {
      this.result = null;
      await this.apply( await Api.startRoom( this.code ) );
    } catch ( error ) {
      App.showError( error.message );
    }
  },

  async leave() {
    const code = this.code;
    this.disconnect();
    try {
      await Api.leaveRoom( code );
    } catch ( error ) {
      // Already gone from it: the lobby is where they wanted to be anyway.
    }
    Nav.go( "/play/race" );
  },

  async copyLink() {
    const link = window.location.origin + "/play/race/" + this.code;
    try {
      await navigator.clipboard.writeText( link );
      Dom.toast( I18n.get( "room.link_copied" ) , "ok" );
    } catch ( error ) {
      App.showError( link );
    }
  },

  async changeOptions() {
    const before = { lang: this.room.lang , length: this.room.length };
    const after = { lang: Dom.get( "room-lang" ).value , length: Dom.get( "room-length" ).value };
    const code = this.code;
    const set = async ( options ) => this.apply( await Api.roomOptions( code , options ) );
    try {
      await Undo.run( {
        label: I18n.get( "undo.room_options" ),
        // Replaying it must not leave the room: Nav would open the lobby.
        screen: null,
        do: () => set( after ),
        undo: () => set( before ),
      } );
    } catch ( error ) {
      App.showError( error.message );
      Dom.get( "room-lang" ).value = before.lang;
      Dom.get( "room-length" ).value = before.length;
    }
  },

  async addBot() {
    const level = Dom.get( "room-bot-level" ).value;
    const code = this.code;
    let key = "";
    const add = async () => {
      const room = await Api.addBot( code , { level: level } );
      const known = new Set( ( this.room ? this.room.racers : [] ).map( ( racer ) => racer.key ) );
      const added = room.racers.filter( ( racer ) => racer.bot && !known.has( racer.key ) ).pop();
      key = added ? added.key : "";
      await this.apply( room );
    };
    try {
      await Undo.run( {
        label: I18n.get( "undo.room_bot_added" ),
        screen: null,
        do: add,
        undo: async () => { if ( key ) await this.apply( await Api.removeBot( code , key ) ); },
      } );
    } catch ( error ) {
      App.showError( error.message );
    }
  },

  async removeBot( racer ) {
    const code = this.code;
    let key = racer.key;
    try {
      await Undo.run( {
        label: I18n.get( "undo.room_bot_removed" ),
        screen: null,
        toast: true,
        do: async () => this.apply( await Api.removeBot( code , key ) ),
        undo: async () => {
          const room = await Api.addBot( code , { level: racer.bot } );
          const added = room.racers.filter( ( each ) => each.bot ).pop();
          if ( added ) key = added.key;
          await this.apply( room );
        },
      } );
    } catch ( error ) {
      App.showError( error.message );
    }
  },

  langOf( id ) {
    const langs = Passages.index ? Passages.index.languages : [];
    return langs.find( ( lang ) => lang.id === id ) || { id: id , name: id , unit: "wpm" };
  },
};
