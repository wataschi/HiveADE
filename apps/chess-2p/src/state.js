window.ChessState = {
  white: true,
  board: [],
  selected: null,
  validTargets: [],
  history: [],
  gameOver: false,
  pieces: {
    K: "\u2654", Q: "\u2655", R: "\u2656", B: "\u2657", N: "\u2658", P: "\u2659",
    k: "\u265A", q: "\u265B", r: "\u265C", b: "\u265D", n: "\u265E", p: "\u265F",
  },
  startFen: "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR",
  parseFen: function (fen) {
    var rows = fen.split("/");
    var out = [];
    for (var r = 0; r < 8; r++) {
      var row = [];
      for (var c = 0; c < rows[r].length; c++) {
        var ch = rows[r][c];
        if (/\d/.test(ch)) {
          var n = parseInt(ch, 10);
          for (var i = 0; i < n; i++) row.push("");
        } else {
          row.push(ch);
        }
      }
      out.push(row);
    }
    return out;
  },
  reset: function () {
    this.board = this.parseFen(this.startFen);
    this.white = true;
    this.selected = null;
    this.validTargets = [];
    this.history = [];
    this.gameOver = false;
  },
  pieceColor: function (code) {
    if (!code) return null;
    return code === code.toUpperCase() ? "w" : "b";
  },
};
