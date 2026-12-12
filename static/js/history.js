// The History screen: your best and average speed per language, and every
// race you finished, newest first. A race can be deleted (with undo), which
// takes it out of the stats too.
const History = {
  langs: [],

  async init( me ) {
    Dom.show( Dom.get( "history-panel" ) , true );
    this.langs = await Passages.languages();
    const filter = Dom.get( "history-lang" );
    Dom.swap( filter ,
      Dom.el( "option" , { text: I18n.get( "history.all_languages" ) , attrs: { value: "" } } ),
      ...this.langs.map( ( lang ) => Dom.el( "option" , { text: lang.name , attrs: { value: lang.id } } ) ),
    );
    filter.addEventListener( "change" , () => this.refreshRaces() );
    Pager.sortable( "history-table" , () => this.refreshRaces() );
    // Races are added on the Practice screen, so coming here reads them again.
    window.addEventListener( "nav" , () => {
      if ( Nav.current() === "history" ) this.refresh();
    } );
  },

  langOf( id ) {
    return this.langs.find( ( lang ) => lang.id === id ) || { id: id , name: id , unit: "wpm" };
  },

  speed( lang , wpm , cpm ) {
    const cpmLang = lang.unit === "cpm";
    return I18n.get( cpmLang ? "race.speed_cpm" : "race.speed_wpm" ).replace( "{n}" , String( Math.round( cpmLang ? cpm : wpm ) ) );
  },

  async refresh() {
    await Promise.all( [ this.refreshStats() , this.refreshRaces() ] );
  },

  async refreshStats() {
    let stats;
    try {
      stats = await Api.raceStats();
    } catch ( error ) {
      App.showError( error.message );
      return;
    }
    const rows = stats.languages.map( ( row ) => {
      const lang = this.langOf( row.lang );
      return Dom.el( "tr" , { children: [
        Dom.el( "td" , { text: lang.name } ),
        Dom.el( "td" , { class: "text-end" , text: String( row.races ) } ),
        Dom.el( "td" , { class: "text-end text-nowrap" , text: this.speed( lang , row.best_wpm , row.best_cpm ) } ),
        Dom.el( "td" , { class: "text-end text-nowrap" , text: this.speed( lang , row.average_wpm , row.average_cpm ) } ),
        Dom.el( "td" , { class: "text-end text-nowrap" , text: I18n.get( "race.accuracy_value" ).replace( "{n}" , String( row.average_accuracy ) ) } ),
      ] } );
    } );
    Dom.swap( Dom.get( "history-stats-table" ).querySelector( "tbody" ) , ...rows );
    Dom.show( Dom.get( "history-stats-table" ).closest( ".table-responsive" ) , rows.length > 0 );
    Dom.show( Dom.get( "history-stats-empty" ) , rows.length === 0 );
  },

  async refreshRaces() {
    const params = { ...Pager.params( "history-table" ) , lang: Dom.get( "history-lang" ).value };
    await Pager.load( "history-table" , "races" , ( offset ) => Api.races( offset , params ) , this.renderRow.bind( this ) );
  },

  renderRow( race ) {
    const lang = this.langOf( race.lang );
    const seconds = Math.round( race.duration_ms / 1000 );
    const cells = [
      Dom.el( "td" , { class: "text-nowrap" , children: [ Dom.when( race.created_at ) ] } ),
      Dom.el( "td" , { text: lang.name } ),
      Dom.el( "td" , { class: "text-end text-nowrap" , text: this.speed( lang , race.wpm , race.cpm ) } ),
      Dom.el( "td" , { class: "text-end text-nowrap" , text: I18n.get( "race.accuracy_value" ).replace( "{n}" , String( race.accuracy ) ) } ),
      Dom.el( "td" , { class: "text-end text-nowrap" , text: Math.floor( seconds / 60 ) + ":" + String( seconds % 60 ).padStart( 2 , "0" ) } ),
      Dom.el( "td" , { class: "text-nowrap" , children: [ Dom.rowActions( lang.name , [
        Dom.el( "button" , {
          class: "btn btn-sm btn-outline-danger",
          attrs: { "data-write": "" },
          text: I18n.get( "history.delete_button" ),
          on: { click: () => this.remove( race ) },
        } ),
      ] ) ] } ),
    ];
    Dom.get( "history-table" ).querySelector( "tbody" ).appendChild( Dom.el( "tr" , { children: cells } ) );
  },

  async remove( race ) {
    try {
      await Api.deleteRace( race.id );
      await this.refresh();
    } catch ( error ) {
      App.showError( error.message );
      return;
    }
    Undo.record( {
      label: I18n.get( "undo.deleted_race" ),
      toast: true,
      undo: async () => { await Api.restoreRace( race.id ); await this.refresh(); },
      redo: async () => { await Api.deleteRace( race.id ); await this.refresh(); },
    } );
  },
};
