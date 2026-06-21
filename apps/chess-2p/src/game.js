(function () {
  var S = window.ChessState;
  if (!S) {
    console.error("ChessState missing — state.js must load before game.js");
    return;
  }

  function pieceChar(code) {
    return S.pieces[code] || "";
  }

  function inBounds(r, c) {
    return r >= 0 && r < 8 && c >= 0 && c < 8;
  }

  function findKing(white, board) {
    var target = white ? "K" : "k";
    for (var r = 0; r < 8; r++) {
      for (var c = 0; c < 8; c++) {
        if (board[r][c] === target) return { r: r, c: c };
      }
    }
    return null;
  }

  function isAttacked(r, c, byWhite, board) {
    for (var rr = 0; rr < 8; rr++) {
      for (var cc = 0; cc < 8; cc++) {
        var p = board[rr][cc];
        if (!p) continue;
        if (S.pieceColor(p) !== (byWhite ? "w" : "b")) continue;
        if (canAttack(p, rr, cc, r, c, board)) return true;
      }
    }
    return false;
  }

  function canAttack(piece, fr, fc, tr, tc, board) {
    var dr = tr - fr;
    var dc = tc - fc;
    var ad = Math.abs(dr);
    var ac = Math.abs(dc);
    var type = piece.toLowerCase();

    if (type === "p") {
      var dir = piece === piece.toUpperCase() ? -1 : 1;
      return ad === 1 && ac === 1 && dr === dir;
    }
    if (type === "n") return (ad === 2 && ac === 1) || (ad === 1 && ac === 2);
    if (type === "k") return ad <= 1 && ac <= 1;

    if (type === "b" || type === "q") {
      if (ad === ac && ad > 0) {
        var sx = dc > 0 ? 1 : -1;
        var sy = dr > 0 ? 1 : -1;
        for (var i = 1; i < ad; i++) {
          if (board[fr + sy * i][fc + sx * i]) return false;
        }
        return true;
      }
    }
    if (type === "r" || type === "q") {
      if ((ad === 0 && ac > 0) || (ac === 0 && ad > 0)) {
        var stepR = dr === 0 ? 0 : dr > 0 ? 1 : -1;
        var stepC = dc === 0 ? 0 : dc > 0 ? 1 : -1;
        var dist = Math.max(ad, ac);
        for (var j = 1; j < dist; j++) {
          if (board[fr + stepR * j][fc + stepC * j]) return false;
        }
        return true;
      }
    }
    return false;
  }

  function rawMoves(r, c, board) {
    var piece = board[r][c];
    if (!piece) return [];
    var moves = [];
    var type = piece.toLowerCase();
    var white = piece === piece.toUpperCase();

    function add(tr, tc) {
      if (!inBounds(tr, tc)) return;
      var target = board[tr][tc];
      if (target && S.pieceColor(target) === (white ? "w" : "b")) return;
      moves.push({ r: tr, c: tc, capture: !!target });
    }

    if (type === "p") {
      var dir = white ? -1 : 1;
      var start = white ? 6 : 1;
      if (!board[r + dir][c]) {
        moves.push({ r: r + dir, c: c, capture: false });
        if (r === start && !board[r + 2 * dir][c]) {
          moves.push({ r: r + 2 * dir, c: c, capture: false });
        }
      }
      [-1, 1].forEach(function (dc) {
        var tr = r + dir;
        var tc = c + dc;
        if (inBounds(tr, tc) && board[tr][tc] && S.pieceColor(board[tr][tc]) !== (white ? "w" : "b")) {
          moves.push({ r: tr, c: tc, capture: true });
        }
      });
      return moves;
    }

    if (type === "n") {
      [[-2, -1], [-2, 1], [-1, -2], [-1, 2], [1, -2], [1, 2], [2, -1], [2, 1]].forEach(function (d) {
        add(r + d[0], c + d[1]);
      });
      return moves;
    }

    if (type === "k") {
      for (var dr = -1; dr <= 1; dr++) {
        for (var dc = -1; dc <= 1; dc++) {
          if (dr || dc) add(r + dr, c + dc);
        }
      }
      return moves;
    }

    var dirs = [];
    if (type === "b" || type === "q") dirs = dirs.concat([[1, 1], [1, -1], [-1, 1], [-1, -1]]);
    if (type === "r" || type === "q") dirs = dirs.concat([[1, 0], [-1, 0], [0, 1], [0, -1]]);

    dirs.forEach(function (d) {
      for (var step = 1; step < 8; step++) {
        var tr = r + d[0] * step;
        var tc = c + d[1] * step;
        if (!inBounds(tr, tc)) break;
        if (board[tr][tc]) {
          if (S.pieceColor(board[tr][tc]) !== (white ? "w" : "b")) {
            moves.push({ r: tr, c: tc, capture: true });
          }
          break;
        }
        moves.push({ r: tr, c: tc, capture: false });
      }
    });
    return moves;
  }

  function applyMove(board, from, to) {
    var next = board.map(function (row) {
      return row.slice();
    });
    var piece = next[from.r][from.c];
    next[to.r][to.c] = piece;
    next[from.r][from.c] = "";
    if (piece.toLowerCase() === "p") {
      if (piece === "P" && to.r === 0) next[to.r][to.c] = "Q";
      if (piece === "p" && to.r === 7) next[to.r][to.c] = "q";
    }
    return next;
  }

  function legalMoves(r, c) {
    var piece = S.board[r][c];
    if (!piece) return [];
    var white = piece === piece.toUpperCase();
    return rawMoves(r, c, S.board).filter(function (m) {
      var trial = applyMove(S.board, { r: r, c: c }, m);
      var king = findKing(white, trial);
      if (!king) return false;
      return !isAttacked(king.r, king.c, !white, trial);
    });
  }

  function squareLabel(r, c) {
    return String.fromCharCode(97 + c) + (8 - r);
  }

  function render() {
    var boardEl = document.getElementById("board");
    var statusEl = document.getElementById("status");
    var histEl = document.getElementById("history");
    if (!boardEl) return;

    var king = findKing(S.white, S.board);
    var inCheck = king && isAttacked(king.r, king.c, !S.white, S.board);

    boardEl.innerHTML = "";
    for (var r = 0; r < 8; r++) {
      for (var c = 0; c < 8; c++) {
        var sq = document.createElement("div");
        sq.className = "sq " + ((r + c) % 2 === 0 ? "light" : "dark");
        sq.dataset.r = String(r);
        sq.dataset.c = String(c);

        var code = S.board[r][c];
        if (code) {
          var span = document.createElement("span");
          span.className = "piece " + (code === code.toUpperCase() ? "piece-w" : "piece-b");
          span.textContent = pieceChar(code);
          sq.appendChild(span);
        }

        if (S.selected && S.selected.r === r && S.selected.c === c) {
          sq.classList.add("selected");
        }
        if (S.validTargets.some(function (t) {
          return t.r === r && t.c === c && !t.capture;
        })) {
          sq.classList.add("valid");
        }
        if (S.validTargets.some(function (t) {
          return t.r === r && t.c === c && t.capture;
        })) {
          sq.classList.add("capture");
        }
        if (inCheck && king && king.r === r && king.c === c) {
          sq.classList.add("check");
        }

        sq.addEventListener("click", onSquareClick);
        boardEl.appendChild(sq);
      }
    }

    if (statusEl) {
      if (S.gameOver) {
        statusEl.textContent = S.history[S.history.length - 1] || "Гра завершена";
        statusEl.classList.add("status-over");
      } else {
        statusEl.textContent = (S.white ? "Хід білих" : "Хід чорних") + (inCheck ? " · Шах!" : "");
        statusEl.classList.remove("status-over");
      }
    }

    if (histEl) {
      histEl.innerHTML = "";
      S.history.forEach(function (m) {
        var li = document.createElement("li");
        li.textContent = m;
        histEl.appendChild(li);
      });
    }
  }

  function hasAnyLegalMove(white) {
    for (var r = 0; r < 8; r++) {
      for (var c = 0; c < 8; c++) {
        var p = S.board[r][c];
        if (!p) continue;
        if ((p === p.toUpperCase()) !== white) continue;
        if (legalMoves(r, c).length) return true;
      }
    }
    return false;
  }

  function onSquareClick(ev) {
    if (S.gameOver) return;
    var r = parseInt(ev.currentTarget.dataset.r, 10);
    var c = parseInt(ev.currentTarget.dataset.c, 10);
    var piece = S.board[r][c];
    var isOwn = piece && (piece === piece.toUpperCase()) === S.white;

    if (S.selected) {
      var hit = S.validTargets.find(function (t) {
        return t.r === r && t.c === c;
      });
      if (hit) {
        var from = S.selected;
        var moving = S.board[from.r][from.c];
        var note =
          pieceChar(moving) +
          " " +
          squareLabel(from.r, from.c) +
          "\u2192" +
          squareLabel(r, c) +
          (hit.capture ? " \u00d7" : "");
        S.board = applyMove(S.board, from, { r: r, c: c });
        S.history.push(note);
        S.white = !S.white;
        S.selected = null;
        S.validTargets = [];

        if (!hasAnyLegalMove(S.white)) {
          S.gameOver = true;
          var mateKing = findKing(S.white, S.board);
          var chk = mateKing && isAttacked(mateKing.r, mateKing.c, !S.white, S.board);
          S.history.push(chk ? "Мат!" : "Пат — нічия");
        }
      } else if (isOwn) {
        S.selected = { r: r, c: c };
        S.validTargets = legalMoves(r, c);
      } else {
        S.selected = null;
        S.validTargets = [];
      }
    } else if (isOwn) {
      S.selected = { r: r, c: c };
      S.validTargets = legalMoves(r, c);
    }
    render();
  }

  function init() {
    S.reset();
    render();
    var btn = document.getElementById("newGame");
    if (btn) {
      btn.addEventListener("click", function () {
        S.reset();
        render();
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
