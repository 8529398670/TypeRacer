// The passage and the input a race is typed in, shared by Practice and Race.
//
// TypingBox.attach( { passage , input , onChange , onFinish , onEscape } )
// wires a passage element and a text input once and returns a box:
//   box.load( lang , text , skipIndent )  a fresh race, input closed
//   box.open()                            the race is on: input open, focused
//   box.close()                           input closed, the race kept
//   box.race                              the race_engine.js race
// onChange runs after every keystroke that changed something, onFinish once
// the passage is done (the box closes itself first), onEscape on Esc.
//
// The typing rules live in race_engine.js. Here: IME composition, Enter and
// Tab in code, no pasting, and drawing the passage as done, wrong, cursor and
// the rest.
const TypingBox = {
  attach( options ) {
    const box = {
      passage: options.passage,
      input: options.input,
      lang: null,
      race: null,
      isOpen: false,
      composing: false,

      load( lang , text , skipIndent ) {
        this.lang = lang;
        this.isOpen = false;
        this.race = RaceEngine.create( text , {
          chunking: lang.kind === "code" ? "lines" : ( lang.chunking || "words" ),
          skipIndent: lang.kind === "code" && Boolean( skipIndent ),
        } );
        RaceEngine.skipIndentAt( this.race );
        this.input.value = "";
        this.input.disabled = true;
        this.input.setAttribute( "lang" , lang.kind === "code" ? "en" : lang.id );
        this.input.setAttribute( "dir" , lang.dir );
        this.render();
      },

      open() {
        this.isOpen = true;
        this.input.disabled = false;
        this.input.focus();
      },

      close() {
        this.isOpen = false;
        this.input.disabled = true;
        this.input.blur();
      },

      // raw is the input's text, or what a key typed into it: a text input
      // drops a newline put in its value, so Enter's text comes here directly.
      onInput( raw ) {
        if ( !this.isOpen ) return;
        const left = RaceEngine.input( this.race , raw === undefined ? this.input.value : raw , performance.now() );
        if ( this.input.value !== left ) this.input.value = left;
        this.render();
        if ( options.onChange ) options.onChange();
        if ( RaceEngine.finished( this.race ) ) {
          this.close();
          if ( options.onFinish ) options.onFinish();
        }
      },

      onKey( event ) {
        if ( event.key === "Escape" ) {
          if ( options.onEscape ) {
            event.preventDefault();
            options.onEscape();
          }
          return;
        }
        if ( !this.isOpen || !this.lang || this.lang.kind !== "code" || this.composing ) return;
        if ( event.key !== "Enter" && event.key !== "Tab" ) return;
        // Tab never leaves the race; Enter types the newline the input cannot hold.
        event.preventDefault();
        const typed = RaceEngine.typeWhitespace( this.race , event.key );
        if ( typed === null ) {
          // Enter where no newline belongs: a mistake like any other key.
          if ( event.key === "Enter" ) {
            this.input.value = this.input.value + "↵";
            this.onInput();
          }
          return;
        }
        this.onInput( typed );
      },

      // The passage, cut where the race has reached: done, the wrong stretch,
      // the cursor, and the rest. Built aside and swapped in at once.
      render() {
        const race = this.race;
        if ( !race || !this.lang ) return;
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
        this.passage.setAttribute( "dir" , this.lang.dir );
        this.passage.setAttribute( "lang" , this.lang.kind === "code" ? "en" : this.lang.id );
        this.passage.classList.toggle( "race-code" , this.lang.kind === "code" );
        Dom.swap( this.passage , ...pieces );
        this.input.classList.toggle( "is-invalid" , race.matched < race.value.length );
      },
    };

    const input = box.input;
    input.addEventListener( "compositionstart" , () => { box.composing = true; } );
    input.addEventListener( "compositionend" , () => {
      box.composing = false;
      box.onInput();
    } );
    input.addEventListener( "input" , ( event ) => {
      if ( box.composing || event.isComposing ) return;
      box.onInput();
    } );
    input.addEventListener( "keydown" , ( event ) => box.onKey( event ) );
    // A race is typed, not pasted.
    [ "paste" , "drop" ].forEach( ( name ) => input.addEventListener( name , ( event ) => event.preventDefault() ) );
    // A click anywhere on the passage puts the keyboard back in the race.
    box.passage.addEventListener( "click" , () => {
      if ( box.isOpen ) input.focus();
    } );
    return box;
  },
};
