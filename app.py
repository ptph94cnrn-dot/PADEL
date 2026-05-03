import os
import uuid
from datetime import datetime
from itertools import combinations
from urllib.parse import urlparse

from flask import Flask, render_template, request, redirect, url_for, flash, abort
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")

# Lokal: SQLite. Online/Render: DATABASE_URL setzen, z. B. Postgres von Supabase/Render/Neon.
db_url = os.environ.get("DATABASE_URL", "sqlite:///padel_pro.db")
# Render/Supabase liefern manchmal postgres://, SQLAlchemy braucht postgresql://
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Tournament(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(12), unique=True, nullable=False, default=lambda: uuid.uuid4().hex[:8])
    name = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="created")  # created, running, finished
    courts = db.Column(db.Integer, nullable=False, default=2)
    double_round = db.Column(db.Boolean, nullable=False, default=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    owner = db.relationship("User", backref="tournaments")
    teams = db.relationship("Team", backref="tournament", cascade="all, delete-orphan", order_by="Team.id")
    matches = db.relationship("Match", backref="tournament", cascade="all, delete-orphan", order_by="Match.round_no, Match.court_no, Match.id")


class Player(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Team(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    tournament_id = db.Column(db.Integer, db.ForeignKey("tournament.id"), nullable=False)
    player1_id = db.Column(db.Integer, db.ForeignKey("player.id"), nullable=True)
    player2_id = db.Column(db.Integer, db.ForeignKey("player.id"), nullable=True)

    player1 = db.relationship("Player", foreign_keys=[player1_id])
    player2 = db.relationship("Player", foreign_keys=[player2_id])


class Match(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey("tournament.id"), nullable=False)
    team1_id = db.Column(db.Integer, db.ForeignKey("team.id"), nullable=False)
    team2_id = db.Column(db.Integer, db.ForeignKey("team.id"), nullable=False)
    score1 = db.Column(db.Integer, nullable=True)
    score2 = db.Column(db.Integer, nullable=True)
    phase = db.Column(db.String(30), nullable=False, default="group")  # group, final, third
    round_no = db.Column(db.Integer, nullable=False, default=1)
    court_no = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    team1 = db.relationship("Team", foreign_keys=[team1_id])
    team2 = db.relationship("Team", foreign_keys=[team2_id])


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


def get_or_create_player(name):
    name = name.strip()
    existing = Player.query.filter(db.func.lower(Player.name) == name.lower()).first()
    if existing:
        return existing
    player = Player(name=name)
    db.session.add(player)
    db.session.flush()
    return player


def distribute_matches(match_pairs, courts):
    """Einfache Court-Verteilung. Pro Runde bis zu `courts` Spiele."""
    rounds = []
    for i in range(0, len(match_pairs), courts):
        rounds.append(match_pairs[i:i + courts])
    return rounds


def create_group_matches(tournament):
    team_ids = [team.id for team in tournament.teams]
    pairs = list(combinations(team_ids, 2))
    if tournament.double_round:
        pairs += [(b, a) for a, b in pairs]

    rounds = distribute_matches(pairs, max(1, tournament.courts))
    for round_index, round_pairs in enumerate(rounds, start=1):
        for court_index, (team1_id, team2_id) in enumerate(round_pairs, start=1):
            db.session.add(Match(
                tournament_id=tournament.id,
                team1_id=team1_id,
                team2_id=team2_id,
                phase="group",
                round_no=round_index,
                court_no=court_index,
            ))


def table_for_tournament(tournament):
    rows = {}
    for team in tournament.teams:
        rows[team.id] = {
            "team": team,
            "played": 0,
            "points": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "gf": 0,
            "ga": 0,
            "diff": 0,
        }

    for match in tournament.matches:
        if match.phase != "group" or match.score1 is None or match.score2 is None:
            continue
        a = rows[match.team1_id]
        b = rows[match.team2_id]
        a["played"] += 1
        b["played"] += 1
        a["gf"] += match.score1
        a["ga"] += match.score2
        b["gf"] += match.score2
        b["ga"] += match.score1
        if match.score1 > match.score2:
            a["points"] += 3
            a["wins"] += 1
            b["losses"] += 1
        elif match.score2 > match.score1:
            b["points"] += 3
            b["wins"] += 1
            a["losses"] += 1
        else:
            a["points"] += 1
            b["points"] += 1
            a["draws"] += 1
            b["draws"] += 1

    for row in rows.values():
        row["diff"] = row["gf"] - row["ga"]

    return sorted(rows.values(), key=lambda r: (r["points"], r["diff"], r["gf"]), reverse=True)


def ensure_ko_matches(tournament):
    table = table_for_tournament(tournament)
    existing = Match.query.filter(Match.tournament_id == tournament.id, Match.phase.in_(["final", "third"])).count()
    if existing or len(table) < 4:
        return

    first, second, third, fourth = [row["team"] for row in table[:4]]
    max_round = max([m.round_no for m in tournament.matches] or [0])
    db.session.add(Match(tournament_id=tournament.id, team1_id=first.id, team2_id=second.id, phase="final", round_no=max_round + 1, court_no=1))
    db.session.add(Match(tournament_id=tournament.id, team1_id=third.id, team2_id=fourth.id, phase="third", round_no=max_round + 1, court_no=2))
    db.session.commit()


def player_stats(player_id):
    teams = Team.query.filter((Team.player1_id == player_id) | (Team.player2_id == player_id)).all()
    team_ids = [t.id for t in teams]
    matches = Match.query.filter(
        Match.score1.isnot(None),
        Match.score2.isnot(None),
        (Match.team1_id.in_(team_ids)) | (Match.team2_id.in_(team_ids))
    ).all() if team_ids else []

    total = wins = draws = losses = gf = ga = 0
    history = []
    for m in matches:
        if m.team1_id in team_ids:
            own, opp = m.score1, m.score2
        else:
            own, opp = m.score2, m.score1
        total += 1
        gf += own
        ga += opp
        if own > opp:
            wins += 1
            result = "Sieg"
        elif own < opp:
            losses += 1
            result = "Niederlage"
        else:
            draws += 1
            result = "Unentschieden"
        history.append({"date": m.created_at.strftime("%d.%m.%Y"), "own": own, "opp": opp, "result": result})

    winrate = round((wins / total) * 100, 1) if total else 0
    diff = gf - ga
    skill = round(winrate + diff * 0.5 + total * 0.8, 1)
    return {"total": total, "wins": wins, "draws": draws, "losses": losses, "gf": gf, "ga": ga, "diff": diff, "winrate": winrate, "skill": skill, "history": history[-20:]}


def coach_tips(stats):
    tips = []
    if stats["total"] < 5:
        tips.append("Noch wenige Spiele: Spiele mindestens 5 Matches, damit die Analyse verlässlicher wird.")
    if stats["winrate"] < 40 and stats["total"] >= 3:
        tips.append("Fokus auf Konstanz: Reduziere einfache Fehler und spiele sichere erste Bälle.")
    if stats["diff"] < 0:
        tips.append("Du gibst mehr Games ab als du holst: Arbeite besonders an Defense, Lob und Rückspiel.")
    if stats["winrate"] >= 70 and stats["total"] >= 5:
        tips.append("Starkes Niveau: Trainiere jetzt gezielt Angriff nach Bande und Netzabschluss.")
    if stats["draws"] > stats["wins"] and stats["total"] >= 4:
        tips.append("Viele enge Spiele: Trainiere Match-Tiebreak-Situationen und Kommunikation.")
    if not tips:
        tips.append("Solide Entwicklung: Sammle weiter Matchdaten und achte auf wiederkehrende Muster.")
    return tips


def admin_required(tournament):
    if not current_user.is_authenticated or tournament.owner_id != current_user.id:
        abort(403)


#@app.before_request
#def create_tables_once():
#    db.create_all()


@app.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        if not username or not password:
            flash("Bitte Benutzername und Passwort eingeben.")
            return redirect(url_for("register"))
        if User.query.filter_by(username=username).first():
            flash("Benutzername ist schon vergeben.")
            return redirect(url_for("register"))
        user = User(username=username, password_hash=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return redirect(url_for("dashboard"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = User.query.filter_by(username=request.form["username"].strip()).first()
        if user and check_password_hash(user.password_hash, request.form["password"]):
            login_user(user)
            return redirect(url_for("dashboard"))
        flash("Login fehlgeschlagen.")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    tournaments = Tournament.query.filter_by(owner_id=current_user.id).order_by(Tournament.created_at.desc()).all()
    return render_template("dashboard.html", tournaments=tournaments)


@app.route("/tournaments/new", methods=["GET", "POST"])
@login_required
def create_tournament():
    if request.method == "POST":
        name = request.form["name"].strip()
        courts = max(1, int(request.form.get("courts", 2)))
        double_round = request.form.get("double_round") == "on"
        team_names = request.form.getlist("team_name")
        player1_names = request.form.getlist("player1")
        player2_names = request.form.getlist("player2")

        entries = []
        for team_name, p1, p2 in zip(team_names, player1_names, player2_names):
            if team_name.strip():
                entries.append((team_name.strip(), p1.strip(), p2.strip()))
        if not name or len(entries) < 2:
            flash("Bitte Turniername und mindestens 2 Teams eingeben.")
            return redirect(url_for("create_tournament"))

        t = Tournament(name=name, courts=courts, double_round=double_round, owner_id=current_user.id)
        db.session.add(t)
        db.session.flush()
        for team_name, p1_name, p2_name in entries:
            p1 = get_or_create_player(p1_name) if p1_name else None
            p2 = get_or_create_player(p2_name) if p2_name else None
            db.session.add(Team(name=team_name, tournament_id=t.id, player1_id=p1.id if p1 else None, player2_id=p2.id if p2 else None))
        db.session.flush()
        create_group_matches(t)
        t.status = "running"
        db.session.commit()
        return redirect(url_for("tournament_admin", public_id=t.public_id))
    return render_template("create_tournament.html")


@app.route("/admin/<public_id>", methods=["GET", "POST"])
@login_required
def tournament_admin(public_id):
    t = Tournament.query.filter_by(public_id=public_id).first_or_404()
    admin_required(t)

    if request.method == "POST":
        for match in t.matches:
            s1 = request.form.get(f"score1_{match.id}")
            s2 = request.form.get(f"score2_{match.id}")
            if s1 != "" and s2 != "" and s1 is not None and s2 is not None:
                match.score1 = int(s1)
                match.score2 = int(s2)
        action = request.form.get("action")
        if action == "finish":
            t.status = "finished"
        elif action == "running":
            t.status = "running"
        db.session.commit()
        ensure_ko_matches(t)
        return redirect(url_for("tournament_admin", public_id=t.public_id))

    table = table_for_tournament(t)
    public_url = url_for("tournament_public", public_id=t.public_id, _external=True)
    return render_template("tournament_admin.html", t=t, table=table, public_url=public_url)


@app.route("/t/<public_id>")
def tournament_public(public_id):
    t = Tournament.query.filter_by(public_id=public_id).first_or_404()
    table = table_for_tournament(t)
    return render_template("tournament_public.html", t=t, table=table)


@app.route("/leaderboard")
def leaderboard():
    players = Player.query.order_by(Player.name).all()
    rows = []
    for p in players:
        stats = player_stats(p.id)
        if stats["total"] > 0:
            rows.append({"player": p, "stats": stats})
    rows.sort(key=lambda r: (r["stats"]["skill"], r["stats"]["winrate"], r["stats"]["diff"]), reverse=True)
    return render_template("leaderboard.html", rows=rows)


@app.route("/player/<int:player_id>")
def player(player_id):
    p = Player.query.get_or_404(player_id)
    stats = player_stats(player_id)
    tips = coach_tips(stats)
    return render_template("player.html", player=p, stats=stats, tips=tips)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
