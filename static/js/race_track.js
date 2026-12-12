// The track: one lane per racer, each with a keycap marker that slides toward
// the finish line as its racer's progress grows. Practice has one lane; a
// multiplayer race passes every racer to the same draw().
//
// A racer is { id , name , progress (0-1) , speed (text) , me (bool) }. Lanes
// are made once per racer and then only moved, so the markers glide (CSS
// transition) instead of being rebuilt on every keystroke.
const RaceTrack = {
  draw( holder , racers ) {
    const wanted = racers.map( ( racer ) => String( racer.id ) );
    Array.from( holder.children ).forEach( ( lane ) => {
      if ( !wanted.includes( lane.dataset.racer ) ) lane.remove();
    } );
    racers.forEach( ( racer ) => {
      let lane = holder.querySelector( "[data-racer='" + CSS.escape( String( racer.id ) ) + "']" );
      if ( !lane ) {
        lane = this.lane( racer );
        holder.appendChild( lane );
      }
      this.move( lane , racer );
    } );
  },

  lane( racer ) {
    const initial = Array.from( ( racer.name || "?" ).trim() )[ 0 ] || "?";
    const cap = Dom.el( "span" , { class: "race-cap" , text: initial.toUpperCase() } );
    const runner = Dom.el( "div" , { class: "race-runner" , children: [ cap ] } );
    const name = Dom.el( "span" , { class: "race-lane-name text-truncate" , text: racer.name || "" } );
    const speed = Dom.el( "span" , { class: "race-lane-speed" } );
    const road = Dom.el( "div" , { class: "race-road" , children: [ runner ] } );
    return Dom.el( "div" , {
      class: "race-lane" + ( racer.me ? " race-lane-me" : "" ),
      attrs: { "data-racer": String( racer.id ) },
      children: [
        Dom.el( "div" , { class: "race-lane-label" , children: [ name , speed ] } ),
        road,
      ],
    } );
  },

  move( lane , racer ) {
    const progress = Math.max( 0 , Math.min( 1 , racer.progress || 0 ) );
    lane.querySelector( ".race-runner" ).style.setProperty( "--race-progress" , String( progress ) );
    lane.classList.toggle( "race-lane-done" , progress >= 1 );
    Dom.text( lane.querySelector( ".race-lane-speed" ) , racer.speed || "" );
  },
};
