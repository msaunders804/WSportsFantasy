import psycopg, math
c = psycopg.connect("postgresql://undertow:undertow@localhost:5433/undertow_rec")
q = lambda s, *a: c.execute(s, a).fetchall()
# normalised view: everyone attacks low x; side>0 = shooter's left on the map (rotate away shots 180 deg)
c.execute("""create temp view sh as
 select e.*, g.season_id, g.start_utc, g.home_team_id, g.away_team_id,
   case when e.is_home then e.x else 600-e.x end nx,
   case when e.is_home then e.y-148 else 148-e.y end side,
   case when e.is_home then g.away_team_id else g.home_team_id end def_team
 from shot_event e join game g on g.id=e.game_id
 where e.kind='shot' and e.x is not null and g.season_id in (1,5,8,11) and not e.is_empty_net""")
def lanes(where, *a, label=""):
    r = q(f"""select count(*) n, sum((side>0)::int) l, sum((side<0)::int) r,
       sum(is_goal::int) g, sum((is_goal and side>0)::int) gl, sum((is_goal and side<0)::int) gr,
       sum((abs(side)<=30)::int) mid, sum((is_goal and abs(side)<=30)::int) gmid,
       sum((side>30)::int) wl, sum((is_goal and side>30)::int) gwl, sum((side<-30)::int) wr, sum((is_goal and side<-30)::int) gwr
       from sh where {where}""", *a)[0]
    n,l,rr,g,gl,gr,mid,gmid,wl,gwl,wr,gwr = [x or 0 for x in r]
    if not n: print(label,"none"); return
    print(f"{label:44s} shots {n:5d} L {l/n:5.1%} R {rr/n:5.1%} | goals {g:4d} L {gl} R {gr} ({(gl/g if g else 0):.0%} L) | sh% L {gl/max(l,1):.1%} R {gr/max(rr,1):.1%} | lanes L/M/R shots {wl}/{mid}/{wr} goals {gwl}/{gmid}/{gwr}")
print("teams", q("select id,code from pro_team order by id"))
lanes("game_id=371 and team_id=6", label="TOR in game 371")
lanes("game_id=371 and team_id=11", label="HAM in game 371")
lanes("true", label="League all seasons")
lanes("season_id=11", label="League 2026-27")
lanes("is_home", label="League, home shooters"); lanes("not is_home", label="League, away shooters")
lanes("team_id=6 and season_id=8", label="TOR 2025-26")
lanes("team_id=6 and season_id=11 and game_id<>371", label="TOR this season before")
lanes("def_team=11 and game_id<>371", label="vs HAM, other games")
for gid,name in q("select distinct e.goalie_id, p.first_name||' '||p.last_name from shot_event e join player p on p.id=e.goalie_id where game_id=371"):
    lanes("goalie_id=%s and game_id<>371", gid, label=f"vs {name}, career before")
    lanes("goalie_id=%s and game_id=371", gid, label=f"vs {name}, game 371")
print("TOR goals 371:")
for r in q("select period, period_seconds, p.first_name||' '||p.last_name, nx, side, shot_type, quality_label, is_power_play, gp.last_name from sh join player p on p.id=shooter_id left join player gp on gp.id=goalie_id where game_id=371 and is_goal and team_id=6 order by period, period_seconds"): print("  ",r)
# shooters' own history
for pid,name in q("select distinct shooter_id, p.first_name||' '||p.last_name from sh join player p on p.id=shooter_id where game_id=371 and is_goal and team_id=6"):
    lanes("shooter_id=%s and game_id<>371", pid, label=f"  {name} before")
# distance: net approx at nx=~ 60? check goal x distribution
print("goal nx pctiles", q("select percentile_cont(array[0.05,0.25,0.5,0.75]) within group (order by nx) from sh where is_goal"))
print("min nx of shots", q("select percentile_cont(array[0.01,0.05]) within group (order by nx) from sh"))
# quality
print("quality labels league", q("select quality_label, count(*), round(avg(is_goal::int),3) from sh group by 1 order by 2 desc"))
print("371 by team quality", q("select team_id, quality_label, count(*), sum(is_goal::int) from sh where game_id=371 group by 1,2 order by 1,3 desc"))
# close-range share: distance to net (net at nx~55,side 0)
c.execute("create temp view d as select *, sqrt(power(nx-55,2)+power(side,2))/3.48 as ft from sh")
print("league avg dist/ sh% by band", q("select width_bucket(ft,0,60,4) b, count(*), round(avg(is_goal::int),3) from d group by 1 order by 1"))
print("TOR 371 by band", q("select width_bucket(ft,0,60,4) b, count(*), sum(is_goal::int) from d where game_id=371 and team_id=6 group by 1 order by 1"))
print("HAM 371 by band", q("select width_bucket(ft,0,60,4) b, count(*), sum(is_goal::int) from d where game_id=371 and team_id=11 group by 1 order by 1"))
print("team-game close shots (<15ft) distribution: 371 TOR vs league pctile")
rows = q("select game_id, team_id, sum((ft<15)::int) c, count(*) n, sum(is_goal::int) g from d group by 1,2")
cs = sorted(r[2] for r in rows); me=[r for r in rows if r[0]==371]
print(me, "median close", cs[len(cs)//2], "p90", cs[int(len(cs)*.9)], "max", cs[-1])
# expected goals using league sh% by 15ft band x lane
exp = dict(((b),p) for b,p in q("select width_bucket(ft,0,60,6) b, avg(is_goal::int) from d where game_id<>371 group by 1"))
for t in (6,11):
    xs = q("select width_bucket(ft,0,60,6) from d where game_id=371 and team_id=%s", t)
    print("team",t,"shots",len(xs),"expected goals at league rates by distance", round(sum(float(exp[b[0]]) for b in xs),2))
# periods by goalie
print(q("select gp.last_name, count(*), sum(is_goal::int) from sh left join player gp on gp.id=goalie_id where game_id=371 and team_id=6 group by 1"))
print("HAM season games", q("select id,start_utc::date,home_team_id,away_team_id,home_goals,away_goals from game where season_id=11 and status='final' and (home_team_id in (6,11) or away_team_id in (6,11)) order by start_utc"))
print("binom P(>=7 of 10)", sum(math.comb(10,k) for k in range(7,11))/1024, "P(>=6)", sum(math.comb(10,k) for k in range(6,11))/1024)
