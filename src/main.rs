mod auth;
use axum::{extract::{Form, State, Path, Query}, http::{header, HeaderMap, HeaderValue, StatusCode, Uri}, middleware::{self, Next},
    response::{Html, IntoResponse, Redirect, Response}, routing::{get, post}, Json, Router};
use axum_extra::extract::cookie::{Cookie, Key, PrivateCookieJar, SameSite};
use minijinja::{context, AutoEscape, Environment, Value};
use rand::{distributions::{Distribution, WeightedIndex}, Rng};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha512};
use sqlx::{postgres::{PgPoolOptions, PgRow}, PgPool, Row};
use tokio::sync::Semaphore;
use std::{collections::HashMap, sync::{Arc, Mutex}, time::{SystemTime, UNIX_EPOCH}};

#[derive(Clone)]
struct App { db: PgPool, key: Key, tpl: Arc<Environment<'static>>, hits: Arc<Mutex<HashMap<String, Vec<f64>>>>, kdf: Arc<Semaphore> }
impl axum::extract::FromRef<App> for Key { fn from_ref(a: &App) -> Key { a.key.clone() } }

#[derive(Serialize, Deserialize, Default)]
struct Session { uid: Option<i64>, #[serde(default)] ver: i64, #[serde(default)] exp: i64, csrf: String, flash: Vec<String> }
const DUMMY_HASH: &str = "scrypt:32768:8:1$dummysalt0000000$00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000";
const SESSION_SECS: i64 = 30 * 24 * 3600;

#[derive(Serialize, sqlx::FromRow)]
struct User { id: i64, username: String, balance: i64, role: String, is_banned: i32, play_seq: i64, unread: i64 }

#[derive(Serialize, sqlx::FromRow)]
struct Prize { id: i64, label: String, multiplier: f64, weight: f64 }

#[derive(Deserialize)]
struct Input { #[serde(rename = "_csrf", default)] csrf: String, #[serde(default)] username: String,
    #[serde(default)] password: String, #[serde(default)] stake: String, #[serde(default)] seq: String, #[serde(default)] side: String, #[serde(default)] code: String, #[serde(default)] recipient: String, #[serde(default)] amount: String, #[serde(default)] mine_count: String, #[serde(default)] cell: String }

struct Error(sqlx::Error);
impl From<sqlx::Error> for Error { fn from(e: sqlx::Error) -> Self { Error(e) } }
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        eprintln!("db: {}", self.0);
        (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({"ok": false, "message": "Внутренняя ошибка сервера."}))).into_response()
    }
}
type Res = Result<Response, Error>;

fn now() -> f64 { SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64() }

fn session(jar: &PrivateCookieJar) -> Session {
    let mut s: Session = jar.get("s").and_then(|c| serde_json::from_str(c.value()).ok()).unwrap_or_default();
    if s.uid.is_some() && s.exp < now() as i64 { s = Session::default(); }
    if s.csrf.is_empty() { s.csrf = auth::token(32); }
    s
}

fn save(jar: PrivateCookieJar, s: &Session) -> PrivateCookieJar {
    let secure = std::env::var("COOKIE_SECURE").map_or(true, |v| v != "0");
    jar.add(Cookie::build(("s", serde_json::to_string(s).unwrap())).path("/").http_only(true)
        .secure(secure).same_site(SameSite::Lax).permanent())
}

async fn user(app: &App, s: &Session) -> Result<Option<User>, sqlx::Error> {
    let Some(uid) = s.uid else { return Ok(None) };
    let u: Option<User> = sqlx::query_as("SELECT u.id,u.username,u.balance,u.role,u.is_banned,u.play_seq,
        (SELECT COUNT(*) FROM notifications n WHERE n.user_id=u.id AND n.read_at IS NULL) AS unread FROM users u WHERE u.id=$1 AND u.session_version=$2")
        .bind(uid).bind(s.ver).fetch_optional(&app.db).await?;
    Ok(u.filter(|u| u.is_banned == 0))
}

/// Рендерит страницу внутри общего макета base.html.
async fn page(app: &App, jar: PrivateCookieJar, name: &str, title: &str, path: &str, extra: Value) -> Res {
    let mut s = session(&jar);
    let u = user(app, &s).await?;
    let flashes = std::mem::take(&mut s.flash);
    if let Some(u) = &u { touch(&app.db, u.id).await?; }
    let online: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM online_visitors WHERE last_seen>$1")
        .bind(now() as i64 - 90).fetch_one(&app.db).await.unwrap_or(1);
    let render = |n: &str, c: Value| app.tpl.get_template(n).and_then(|t| t.render(c));
    let is_secret_admin = u.as_ref().is_some_and(|u| {
        std::env::var("SECRET_ADMIN_LOGIN").ok()
            .is_some_and(|name| name.trim().eq_ignore_ascii_case(&u.username))
    });
    // MiniJinja templates must receive values explicitly; Flask/Jinja globals
    // (csrf_token, get_flashed_messages, is_secret_admin) do not exist in Rust.
    let common = context! {
        csrf => s.csrf.clone(),
        csrf_token => s.csrf.clone(),
        user => u,
        flashes => flashes,
        is_secret_admin => is_secret_admin,
        request => context!{ path => path }
    };
    let html = render(name, context! { ..extra, ..common.clone() }).and_then(|body| render("base.html",
        context! { body => body, title => title, flashes => flashes, online => online, ..common }));
    Ok(match html {
        Ok(h) => (save(jar, &s), Html(h)).into_response(),
        Err(e) => { eprintln!("template: {e:#}"); StatusCode::INTERNAL_SERVER_ERROR.into_response() }
    })
}

async fn touch(db: &PgPool, uid: i64) -> Result<(), sqlx::Error> {
    sqlx::query("INSERT INTO online_visitors(visitor_id,last_seen) VALUES($1,$2) ON CONFLICT(visitor_id) DO UPDATE SET last_seen=$2")
        .bind(uid.to_string()).bind(now() as i64).execute(db).await?;
    Ok(())
}

async fn online_ping(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    let Some(u) = user(&app, &session(&jar)).await? else { return Ok(fail(StatusCode::UNAUTHORIZED, "Войди в аккаунт.")) };
    touch(&app.db, u.id).await?;
    let online: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM online_visitors WHERE last_seen>$1")
        .bind(now() as i64 - 90).fetch_one(&app.db).await?;
    Ok(Json(json!({"ok": true, "online": online})).into_response())
}

fn flash(jar: PrivateCookieJar, mut s: Session, msg: &str, to: &str) -> Res {
    s.flash.push(msg.into());
    Ok((save(jar, &s), Redirect::to(to)).into_response())
}

fn limited(app: &App, key: String, count: usize, secs: f64) -> bool {
    let mut h = app.hits.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let t = now();
    if h.len() >= 5000 {
        h.retain(|_, q| q.last().is_some_and(|x| t - x < 3600.0));
        if h.len() >= 5000 && !h.contains_key(&key) { return true; }
    }
    let q = h.entry(key).or_default();
    q.retain(|x| t - x < secs);
    if q.len() >= count { return true; }
    q.push(t);
    false
}

async fn auth_page(State(app): State<App>, jar: PrivateCookieJar, uri: Uri) -> Res {
    let (file, title) = if uri.path() == "/register" { ("register.html", "Регистрация") } else { ("login.html", "Вход") };
    let year = 1971 + (now() / 31_556_952.0) as i64;
    page(&app, jar, file, title, uri.path(), context! { new_year => year }).await
}

/// scrypt ест ~32 МБ и CPU: не больше двух одновременно и вне потоков async.
async fn kdf<T: Send + 'static>(app: &App, work: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let wait = std::time::Duration::from_secs(5);
    let permit = tokio::time::timeout(wait, app.kdf.clone().acquire_owned()).await.ok()?.ok()?;
    tokio::task::spawn_blocking(move || { let _permit = permit; work() }).await.ok()
}

async fn register(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Res {
    let s = session(&jar);
    if f.csrf != s.csrf { return flash(jar, s, "Страница устарела. Обнови её и попробуй снова.", "/register"); }
    // За прокси IP общий, поэтому лимит общий на все регистрации.
    if limited(&app, "reg".into(), 30, 3600.0) { return flash(jar, s, "Слишком много регистраций. Попробуй позже.", "/register"); }
    let name = f.username.trim();
    let valid = (3..=30).contains(&name.chars().count())
        && name.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, 'А'..='я' | 'Ё' | 'ё' | '_' | '.' | '-'));
    let reserved = std::env::var("SECRET_ADMIN_LOGIN").is_ok_and(|x| x.trim().to_lowercase() == name.to_lowercase());
    if !valid || reserved || !(10..=128).contains(&f.password.chars().count()) {
        return flash(jar, s, "Логин недоступен или некорректен. Используй 3–30 букв, цифр или _ . - ; пароль: 10–128 символов.", "/register");
    }
    let password = f.password.clone();
    let Some(hash) = kdf(&app, move || auth::hash(&password)).await else {
        return flash(jar, s, "Сервер занят. Попробуй ещё раз.", "/register");
    };
    let mut tx = app.db.begin().await?;
    sqlx::query("SELECT pg_advisory_xact_lock(7002)").execute(&mut *tx).await?;
    let id: Option<i64> = sqlx::query_scalar("INSERT INTO users(username,password_hash,balance,created_at)
        SELECT $1,$2,0,$3 WHERE NOT EXISTS (SELECT 1 FROM users WHERE lower(username)=lower($1)) RETURNING id")
        .bind(name).bind(hash).bind(now() as i64).fetch_optional(&mut *tx).await?;
    let Some(id) = id else { return flash(jar, s, "Такой логин уже занят.", "/register") };
    sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,created_at)
        VALUES($1,0,0,'opening','Начальный баланс нового аккаунта',$2)").bind(id).bind(now() as i64).execute(&mut *tx).await?;
    tx.commit().await?;
    flash(jar, s, "Аккаунт создан. Войди в него.", "/login")
}

async fn login(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Res {
    let mut s = session(&jar);
    if f.csrf != s.csrf { return flash(jar, s, "Страница устарела. Обнови её и попробуй снова.", "/login"); }
    let name = f.username.trim();
    if name.chars().count() > 64 || f.password.len() > 1024 { return flash(jar, s, "Неверный логин или пароль.", "/login"); }
    if limited(&app, format!("login:{}", name.to_lowercase()), 8, 300.0) {
        return flash(jar, s, "Слишком много попыток. Подожди 5 минут.", "/login");
    }
    let row = sqlx::query("SELECT id,password_hash,is_banned,session_version FROM users WHERE lower(username)=lower($1) ORDER BY (username=$1) DESC LIMIT 1")
        .bind(name).fetch_optional(&app.db).await?;
    // Для несуществующего логина тоже считаем scrypt, чтобы время ответа не выдавало аккаунты.
    let stored: String = row.as_ref().map_or_else(|| DUMMY_HASH.into(), |r| r.get("password_hash"));
    let password = f.password.clone();
    let Some(ok) = kdf(&app, move || auth::verify(&password, &stored)).await else {
        return flash(jar, s, "Сервер занят. Попробуй ещё раз.", "/login");
    };
    match row {
        Some(r) if ok => {
            if r.get::<i32, _>("is_banned") != 0 { return flash(jar, s, "Этот аккаунт заблокирован администратором.", "/login"); }
            s = Session { uid: Some(r.get("id")), ver: r.get("session_version"), exp: now() as i64 + SESSION_SECS, csrf: auth::token(32), flash: vec![] };
            Ok((save(jar, &s), Redirect::to("/")).into_response())
        }
        _ => flash(jar, s, "Неверный логин или пароль.", "/login"),
    }
}

async fn logout(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Res {
    let s = session(&jar);
    if f.csrf != s.csrf { return Ok(StatusCode::BAD_REQUEST.into_response()); }
    // Новая версия сессии делает недействительными и скопированные cookie.
    if let Some(u) = user(&app, &s).await? {
        sqlx::query("UPDATE users SET session_version=session_version+1 WHERE id=$1").bind(u.id).execute(&app.db).await?;
    }
    Ok((jar.remove(Cookie::build("s").path("/")), Redirect::to("/")).into_response())
}

async fn prizes(db: &PgPool) -> Result<Vec<Prize>, sqlx::Error> {
    sqlx::query_as("SELECT id,label,multiplier,weight FROM prizes WHERE active=1 AND weight>0 ORDER BY id").fetch_all(db).await
}


// Mines: all state transitions and balance changes are serialized by a per-game
// advisory transaction lock and row-level FOR UPDATE lock. Mine positions are
// never returned while a game is active.
fn mines_multiplier(mine_count: i32, opened_count: usize) -> Option<f64> {
    if !(1..=24).contains(&mine_count) || opened_count == 0 || opened_count > (25 - mine_count) as usize { return None; }
    let mut probability = 1.0_f64;
    for n in 0..opened_count { probability *= (25 - mine_count - n as i32) as f64 / (25.0 - n as f64); }
    if !probability.is_finite() || probability <= 0.0 { return None; }
    Some((0.97 / probability * 10000.0).round() / 10000.0)
}

async fn mines_page(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    let _u = match require_user(&app, &jar).await { Ok(u) => u, Err(r) => return Ok(r) };
    page(&app, jar, "mines.html", "Минное поле", "/mines", context! {}).await
}

async fn mines_state(State(app): State<App>, jar: PrivateCookieJar) -> Response {
    let u = match require_user(&app, &jar).await { Ok(u) => u, Err(r) => return r };
    let game = sqlx::query("SELECT id,stake,mine_count,opened,multiplier FROM mine_games WHERE user_id=$1 AND status='playing' ORDER BY id DESC LIMIT 1")
        .bind(u.id).fetch_optional(&app.db).await;
    let balance: i64 = match sqlx::query_scalar("SELECT balance FROM users WHERE id=$1").bind(u.id).fetch_one(&app.db).await { Ok(v)=>v,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.") };
    match game {
        Ok(Some(g)) => {
            let opened_raw: String = g.try_get("opened").unwrap_or_else(|_| "[]".to_string());
            let opened: serde_json::Value = serde_json::from_str(&opened_raw).unwrap_or(json!([]));
            Json(json!({"game":{"id":g.get::<i64,_>("id"),"stake":g.get::<i64,_>("stake"),"mine_count":g.get::<i32,_>("mine_count"),"opened":opened,"multiplier":g.get::<f64,_>("multiplier")},"balance":balance})).into_response()
        },
        Ok(None) => Json(json!({"game":null,"balance":balance})).into_response(),
        Err(e) => { eprintln!("mines state: {e}"); fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.") }
    }
}

async fn mines_start(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Response {
    let s = session(&jar);
    if f.csrf != s.csrf { return fail(StatusCode::BAD_REQUEST,"Страница устарела."); }
    let u = match require_user(&app,&jar).await { Ok(u)=>u,Err(r)=>return r };
    let stake = f.stake.trim().parse::<i64>().ok().filter(|v| (1..=1_000_000_000).contains(v));
    let count = f.mine_count.trim().parse::<i32>().ok().filter(|v| (1..=24).contains(v));
    let (Some(stake),Some(count))=(stake,count) else { return fail(StatusCode::BAD_REQUEST,"Ставка от 1 до 1 000 000 000 ₽; количество мин от 1 до 24.") };
    let mut tx = match app.db.begin().await { Ok(t)=>t,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.") };
    // Serialize Mines state transitions per user, not globally. A global lock
    // lets one player's requests stall every other player's game.
    if sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('mines:' || $1::text, 0))")
        .bind(u.id).execute(&mut *tx).await.is_err() {
        return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.");
    }
    let active: Option<i64> = match sqlx::query_scalar("SELECT id FROM mine_games WHERE user_id=$1 AND status='playing' ORDER BY id DESC LIMIT 1 FOR UPDATE").bind(u.id).fetch_optional(&mut *tx).await { Ok(v)=>v,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.") };
    if active.is_some() { return fail(StatusCode::CONFLICT,"Сначала закончи текущую игру."); }
    let changed = sqlx::query("UPDATE users SET balance=balance-$1 WHERE id=$2 AND balance >= $1").bind(stake).bind(u.id).execute(&mut *tx).await;
    if !matches!(changed,Ok(ref r) if r.rows_affected()==1) { return fail(StatusCode::CONFLICT,"Недостаточно средств."); }
    let mut positions: Vec<i32>=(0..25).collect();
    use rand::seq::SliceRandom;
    positions.shuffle(&mut rand::thread_rng()); positions.truncate(count as usize); positions.sort_unstable();
    let mine_json=serde_json::to_string(&positions).unwrap_or_else(|_| "[]".to_string());
    let game_id = match sqlx::query_scalar::<_,i64>("INSERT INTO mine_games(user_id,stake,mine_count,mines,opened,status,payout,multiplier,created_at) VALUES($1,$2,$3,$4,'[]','playing',0,1,$5) RETURNING id")
        .bind(u.id).bind(stake).bind(count).bind(mine_json).bind(now() as i64).fetch_one(&mut *tx).await { Ok(id)=>id, Err(e)=>{eprintln!("mines start insert: {e}");return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось начать игру.");} };
    let ledger=sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) SELECT id,-$1,balance,'mine_bet','Ставка Минное поле',id,$2 FROM users WHERE id=$3")
        .bind(stake).bind(now() as i64).bind(u.id).execute(&mut *tx).await;
    if ledger.is_err() || tx.commit().await.is_err() { return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось сохранить игру."); }
    let balance: i64=sqlx::query_scalar("SELECT balance FROM users WHERE id=$1").bind(u.id).fetch_one(&app.db).await.unwrap_or(0);
    Json(json!({"ok":true,"id":game_id,"stake":stake,"mine_count":count,"balance":balance,"opened":[],"multiplier":1.0})).into_response()
}

async fn mines_pick(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Response {
    let s=session(&jar); if f.csrf!=s.csrf { return fail(StatusCode::BAD_REQUEST,"Страница устарела."); }
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    let idx=match f.cell.trim().parse::<i32>() {Ok(v) if (0..25).contains(&v)=>v,_=>return fail(StatusCode::BAD_REQUEST,"Некорректная клетка.")};
    let mut tx=match app.db.begin().await {Ok(t)=>t,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    // Keep this lock scoped to the current player's game; the row lock below
    // then protects the selected active game within the same transaction.
    if sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('mines:' || $1::text, 0))")
        .bind(u.id).execute(&mut *tx).await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.");}
    let game=sqlx::query("SELECT id,stake,mine_count,mines,opened,multiplier FROM mine_games WHERE user_id=$1 AND status='playing' ORDER BY id DESC LIMIT 1 FOR UPDATE").bind(u.id).fetch_optional(&mut *tx).await;
    let g=match game {Ok(Some(g))=>g,Ok(None)=>return fail(StatusCode::CONFLICT,"Активной игры нет."),Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    let opened_raw:String=g.try_get("opened").unwrap_or_else(|_| "[]".to_string());
    let mut opened:Vec<i32>=serde_json::from_str(&opened_raw).unwrap_or_default();
    let mines_raw:String=g.try_get("mines").unwrap_or_else(|_| "[]".to_string());
    let mines:Vec<i32>=serde_json::from_str(&mines_raw).unwrap_or_default();
    if opened.contains(&idx){return fail(StatusCode::CONFLICT,"Эта клетка уже открыта.");}
    opened.push(idx); let opened_json=serde_json::to_string(&opened).unwrap_or_else(|_| "[]".to_string());
    let balance:i64=sqlx::query_scalar("SELECT balance FROM users WHERE id=$1").bind(u.id).fetch_one(&mut *tx).await.unwrap_or(0);
    if mines.contains(&idx){
        let upd=sqlx::query("UPDATE mine_games SET opened=$1,status='lost',payout=0 WHERE id=$2 AND status='playing'").bind(&opened_json).bind(g.get::<i64,_>("id")).execute(&mut *tx).await;
        if !matches!(upd,Ok(r) if r.rows_affected()==1) || tx.commit().await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось завершить игру.");}
        return Json(json!({"ok":true,"mine":true,"opened":opened,"mines":mines,"multiplier":g.get::<f64,_>("multiplier"),"payout":0,"balance":balance,"message":"Мина! Ставка проиграна."})).into_response();
    }
    let mine_count=g.get::<i32,_>("mine_count");
    let multiplier=match mines_multiplier(mine_count,opened.len()){Some(v)=>v,None=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Некорректное состояние игры.")};
    let payout=((g.get::<i64,_>("stake") as f64)*multiplier).floor().clamp(0.0,i64::MAX as f64) as i64;
    let upd=sqlx::query("UPDATE mine_games SET opened=$1,multiplier=$2,payout=$3 WHERE id=$4 AND status='playing'").bind(&opened_json).bind(multiplier).bind(payout).bind(g.get::<i64,_>("id")).execute(&mut *tx).await;
    if !matches!(upd,Ok(r) if r.rows_affected()==1) || tx.commit().await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось сохранить ход.");}
    Json(json!({"ok":true,"mine":false,"opened":opened,"multiplier":multiplier,"payout":payout,"balance":balance,"message":format!("Кристалл! Можно забрать {} ₽.",money(payout))})).into_response()
}

async fn mines_cashout(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Response {
    let s=session(&jar); if f.csrf!=s.csrf{return fail(StatusCode::BAD_REQUEST,"Страница устарела.");}
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    let mut tx=match app.db.begin().await {Ok(t)=>t,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    // Keep this lock scoped to the current player's game; the row lock below
    // then protects the selected active game within the same transaction.
    if sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('mines:' || $1::text, 0))")
        .bind(u.id).execute(&mut *tx).await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.");}
    let game=sqlx::query("SELECT id,stake,mines,opened,multiplier,payout FROM mine_games WHERE user_id=$1 AND status='playing' ORDER BY id DESC LIMIT 1 FOR UPDATE").bind(u.id).fetch_optional(&mut *tx).await;
    let g=match game{Ok(Some(g))=>g,Ok(None)=>return fail(StatusCode::CONFLICT,"Активной игры нет."),Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    let opened_raw:String=g.try_get("opened").unwrap_or_else(|_| "[]".to_string());
    let opened:Vec<i32>=serde_json::from_str(&opened_raw).unwrap_or_default();
    if opened.is_empty(){return fail(StatusCode::BAD_REQUEST,"Сначала открой хотя бы один кристалл.");}
    let payout=g.get::<i64,_>("payout"); let id=g.get::<i64,_>("id");
    let upd=sqlx::query("UPDATE mine_games SET status='cashed_out' WHERE id=$1 AND status='playing'").bind(id).execute(&mut *tx).await;
    if !matches!(upd,Ok(r) if r.rows_affected()==1){return fail(StatusCode::CONFLICT,"Игра уже завершена.");}
    let credit=sqlx::query("UPDATE users SET balance=balance+$1 WHERE id=$2 AND balance::numeric+$1::numeric<=9223372036854775807")
        .bind(payout).bind(u.id).execute(&mut *tx).await;
    match credit {
        Ok(result) if result.rows_affected()==1 => {},
        Ok(_) => return fail(StatusCode::CONFLICT,"Баланс достиг максимального значения; выигрыш не зачислен."),
        Err(_) => return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось начислить выигрыш."),
    }
    if payout>0 {
        let ledger=sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) SELECT id,$1,balance,'mine_payout','Выплата Минное поле',id,$2 FROM users WHERE id=$3")
            .bind(payout).bind(now() as i64).bind(u.id).execute(&mut *tx).await;
        if ledger.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось записать выплату.");}
    }
    let mines_raw:String=g.try_get("mines").unwrap_or_else(|_| "[]".to_string());
    let mines:Vec<i32>=serde_json::from_str(&mines_raw).unwrap_or_default();
    let multiplier=g.get::<f64,_>("multiplier");
    if tx.commit().await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось завершить игру.");}
    let balance:i64=sqlx::query_scalar("SELECT balance FROM users WHERE id=$1").bind(u.id).fetch_one(&app.db).await.unwrap_or(0);
    Json(json!({"ok":true,"payout":payout,"balance":balance,"mines":mines,"opened":opened,"multiplier":multiplier,"message":format!("Забрано {} ₽.",money(payout))})).into_response()
}

// Crash round state is serialized with the same advisory lock for bets,
// cashouts and round transitions. The crash point is never exposed before loss.
fn crash_multiplier(started_at: f64, at: f64) -> f64 { ((at - started_at).max(0.0) * 0.16).exp().min(99.99) }

async fn advance_crash_round(tx: &mut sqlx::Transaction<'_, sqlx::Postgres>) -> Result<Option<PgRow>, sqlx::Error> {
    sqlx::query("SELECT pg_advisory_xact_lock(7001)").execute(&mut **tx).await?;
    let mut round = sqlx::query("SELECT id,crash_at,started_at,status FROM crash_rounds WHERE status IN ('waiting','running') ORDER BY id DESC LIMIT 1 FOR UPDATE")
        .fetch_optional(&mut **tx).await?;
    let t = now();
    if let Some(ref r) = round {
        let id: i64 = r.get("id");
        let started: f64 = r.get("started_at");
        let crash_at: f64 = r.get("crash_at");
        let status: String = r.get("status");
        if status == "waiting" && t >= started {
            sqlx::query("UPDATE crash_rounds SET status='running' WHERE id=$1 AND status='waiting'").bind(id).execute(&mut **tx).await?;
            round = sqlx::query("SELECT id,crash_at,started_at,status FROM crash_rounds WHERE id=$1").bind(id).fetch_optional(&mut **tx).await?;
        } else if status == "running" && t - started >= crash_at.ln() / 0.16 {
            sqlx::query("UPDATE crash_rounds SET status='crashed' WHERE id=$1 AND status IN ('waiting','running')").bind(id).execute(&mut **tx).await?;
            sqlx::query("UPDATE crash_bets SET status='lost' WHERE round_id=$1 AND status='playing'").bind(id).execute(&mut **tx).await?;
            round = None;
        }
    }
    Ok(round)
}

async fn crash_page(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    if let Err(r) = require_user(&app, &jar).await { return Ok(r); }
    page(&app, jar, "crash.html", "Crash", "/crash", context! {}).await
}

async fn crash_state(State(app): State<App>, jar: PrivateCookieJar) -> Response {
    let u = match require_user(&app, &jar).await { Ok(u)=>u, Err(r)=>return r };
    let mut tx = match app.db.begin().await { Ok(t)=>t, Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.") };
    let round = match advance_crash_round(&mut tx).await { Ok(r)=>r, Err(e)=>{eprintln!("crash state: {e}");return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")} };
    let round_id = if let Some(ref r)=round { Some(r.get::<i64,_>("id")) } else {
        sqlx::query_scalar::<_,i64>("SELECT id FROM crash_rounds WHERE status='crashed' ORDER BY id DESC LIMIT 1").fetch_optional(&mut *tx).await.unwrap_or(None)
    };
    let mut bets_json=Vec::new(); let mut history_json=Vec::new(); let mut mine_json=None;
    if let Some(rid)=round_id {
        if let Ok(rows)=sqlx::query("SELECT b.user_id,b.stake,b.status,b.payout,b.cashout_multiplier,u.username,u.role FROM crash_bets b JOIN users u ON u.id=b.user_id WHERE b.round_id=$1 ORDER BY b.id DESC").bind(rid).fetch_all(&mut *tx).await {
            for b in rows {
                let uid:i64=b.get("user_id"); let username:String=b.get("username"); let role:String=b.get("role");
                let item=json!({"username":username,"role":public_role(&username,&role),"stake":b.get::<i64,_>("stake"),"status":b.get::<String,_>("status"),"payout":b.get::<i64,_>("payout"),"cashout_multiplier":b.try_get::<f64,_>("cashout_multiplier").ok()});
                if round.is_some() && uid==u.id { mine_json=Some(json!({"stake":b.get::<i64,_>("stake"),"status":b.get::<String,_>("status"),"payout":b.get::<i64,_>("payout")})); }
                bets_json.push(item);
            }
        }
    }
    if let Ok(rows)=sqlx::query("SELECT b.stake,b.status,b.payout,b.cashout_multiplier,u.username,u.role FROM crash_bets b JOIN users u ON u.id=b.user_id WHERE b.round_id=(SELECT id FROM crash_rounds WHERE status='crashed' ORDER BY id DESC LIMIT 1) ORDER BY b.id DESC").fetch_all(&mut *tx).await {
        for b in rows { let username:String=b.get("username"); let role:String=b.get("role"); history_json.push(json!({"username":username,"role":public_role(&username,&role),"stake":b.get::<i64,_>("stake"),"status":b.get::<String,_>("status"),"payout":b.get::<i64,_>("payout"),"cashout_multiplier":b.try_get::<f64,_>("cashout_multiplier").ok()})); }
    }
    let last=sqlx::query("SELECT id,crash_at FROM crash_rounds WHERE status='crashed' ORDER BY id DESC LIMIT 1").fetch_optional(&mut *tx).await.ok().flatten();
    let recent=sqlx::query_scalar::<_,f64>("SELECT crash_at FROM crash_rounds WHERE status='crashed' AND COALESCE(started_at,0)+ln(crash_at)/0.16 >= $1 ORDER BY id DESC LIMIT 10").bind(now()-10.0).fetch_all(&mut *tx).await.unwrap_or_default();
    let balance=sqlx::query_scalar::<_,i64>("SELECT balance FROM users WHERE id=$1").bind(u.id).fetch_one(&mut *tx).await.unwrap_or(0);
    let _=tx.commit().await;
    let round_json=round.as_ref().map(|r| json!({"id":r.get::<i64,_>("id"),"status":r.get::<String,_>("status"),"started_at":r.get::<f64,_>("started_at")}));
    let current=round.as_ref().filter(|r| r.get::<String,_>("status")=="running").map(|r| crash_multiplier(r.get::<f64,_>("started_at"), now())).unwrap_or(1.0);
    let last_json=last.map(|r|json!({"id":r.get::<i64,_>("id"),"crash_at":r.get::<f64,_>("crash_at")}));
    Json(json!({"now":now(),"round":round_json,"current_multiplier":current,"last":last_json,"recent":recent,"balance":balance,"mine":mine_json,"bets":bets_json,"history":history_json})).into_response()
}

async fn crash_bet(State(app):State<App>, jar:PrivateCookieJar, Form(f):Form<Input>) -> Response {
    let s=session(&jar); if f.csrf!=s.csrf { return fail(StatusCode::BAD_REQUEST,"Страница устарела."); }
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    let stake=match f.stake.trim().parse::<i64>() {Ok(v) if (1..=1_000_000_000).contains(&v)=>v,_=>return fail(StatusCode::BAD_REQUEST,"Ставка от 1 до 1 000 000 000 ₽.")};
    let mut tx=match app.db.begin().await {Ok(t)=>t,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    let mut round=match advance_crash_round(&mut tx).await {Ok(r)=>r,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    if round.as_ref().is_some_and(|r|r.get::<String,_>("status")!="waiting") { return fail(StatusCode::CONFLICT,"Приём ставок закрыт, жди следующий раунд."); }
    if let Some(ref r)=round { let rid:i64=r.get("id"); let exists=sqlx::query_scalar::<_,i64>("SELECT id FROM crash_bets WHERE round_id=$1 AND user_id=$2").bind(rid).bind(u.id).fetch_optional(&mut *tx).await; if matches!(exists,Ok(Some(_))) {return fail(StatusCode::CONFLICT,"Ты уже участвуешь.");} }
    let debit=sqlx::query("UPDATE users SET balance=balance-$1 WHERE id=$2 AND balance >= $1 AND is_banned=0 RETURNING balance").bind(stake).bind(u.id).fetch_optional(&mut *tx).await;
    let Some(debit)= (match debit {Ok(v)=>v,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}) else {return fail(StatusCode::CONFLICT,"Недостаточно средств.")};
    if round.is_none() {
        let sample=rand::thread_rng().gen_range(0_u32..999_999_u32) as f64 / 1_000_000.0;
        let crash_at=((0.99/(1.0-sample)).clamp(1.01,100.0)*100.0).round()/100.0;
        let created=sqlx::query("INSERT INTO crash_rounds(crash_at,started_at,status) VALUES($1,$2,'waiting') RETURNING id,crash_at,started_at,status").bind(crash_at).bind(now()+15.0).fetch_one(&mut *tx).await;
        match created {Ok(r)=>round=Some(r),Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось создать раунд.")}
    }
    let rid=round.as_ref().unwrap().get::<i64,_>("id");
    if sqlx::query("INSERT INTO crash_bets(round_id,user_id,stake,status,payout,created_at) VALUES($1,$2,$3,'playing',0,$4)").bind(rid).bind(u.id).bind(stake).bind(now() as i64).execute(&mut *tx).await.is_err(){return fail(StatusCode::CONFLICT,"Ставка уже существует или раунд завершён.");}
    let balance:i64=debit.get("balance");
    if sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) VALUES($1,$2,$3,'crash_bet','Ставка Crash',$1,$4)").bind(u.id).bind(-stake).bind(balance).bind(now() as i64).execute(&mut *tx).await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось записать ставку.");}
    if tx.commit().await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось сохранить ставку.");}
    Json(json!({"ok":true,"message":"Ставка принята."})).into_response()
}

async fn crash_cashout(State(app):State<App>, jar:PrivateCookieJar, Form(f):Form<Input>) -> Response {
    let s=session(&jar); if f.csrf!=s.csrf {return fail(StatusCode::BAD_REQUEST,"Страница устарела.");}
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    let mut tx=match app.db.begin().await {Ok(t)=>t,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    let round=match advance_crash_round(&mut tx).await {Ok(r)=>r,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
    let Some(r)=round else{return fail(StatusCode::CONFLICT,"Раунд завершён.")};
    if r.get::<String,_>("status")!="running" {return fail(StatusCode::CONFLICT,"Раунд ещё не начался.");}
    let started:f64=r.get("started_at"); let multiplier=crash_multiplier(started,now());
    let crash_at:f64=r.get("crash_at"); if multiplier>=crash_at {return fail(StatusCode::CONFLICT,"Слишком поздно — краш.");}
    let rid:i64=r.get("id");
    let bet=sqlx::query("UPDATE crash_bets SET status='won',payout=FLOOR(stake::numeric*$1::numeric)::bigint,cashout_multiplier=$1 WHERE round_id=$2 AND user_id=$3 AND status='playing' RETURNING payout")
        .bind(multiplier).bind(rid).bind(u.id).fetch_optional(&mut *tx).await;
    let Some(bet)= (match bet {Ok(v)=>v,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}) else{return fail(StatusCode::CONFLICT,"Активной ставки нет.")};
    let payout:i64=bet.get("payout");
    let credited=sqlx::query("UPDATE users SET balance=balance+$1 WHERE id=$2 AND balance::numeric+$1::numeric<=9223372036854775807 RETURNING balance").bind(payout).bind(u.id).fetch_optional(&mut *tx).await;
    let Some(credited)= (match credited {Ok(v)=>v,Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}) else{return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось начислить выплату.")};
    let balance:i64=credited.get("balance");
    if payout>0 && sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) VALUES($1,$2,$3,'crash_payout',$4,$1,$5)").bind(u.id).bind(payout).bind(balance).bind(format!("Выплата Crash при {multiplier:.2}x")).bind(now() as i64).execute(&mut *tx).await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось записать выплату.");}
    if tx.commit().await.is_err(){return fail(StatusCode::INTERNAL_SERVER_ERROR,"Не удалось завершить cashout.");}
    Json(json!({"ok":true,"message":format!("Забрано {} ₽ при {:.2}x",money(payout),multiplier)})).into_response()
}

async fn crash_wait(State(app):State<App>, jar:PrivateCookieJar, Path(round_id):Path<i64>) -> Response {
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    // Bound each long-poll to 20 seconds; no unbounded task or per-user thread is retained.
    let deadline=tokio::time::Instant::now()+std::time::Duration::from_secs(20);
    loop {
        let mut tx=match app.db.begin().await {Ok(t)=>t,Err(_)=>return fail(StatusCode::SERVICE_UNAVAILABLE,"База данных недоступна.")};
        let current=advance_crash_round(&mut tx).await;
        let row=sqlx::query("SELECT crash_at,started_at,status FROM crash_rounds WHERE id=$1").bind(round_id).fetch_optional(&mut *tx).await;
        let _=tx.commit().await;
        let row=match row {Ok(Some(r))=>r,Ok(None)=>return fail(StatusCode::NOT_FOUND,"Раунд не найден."),Err(_)=>return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")};
        let status:String=row.get("status"); let started:f64=row.get("started_at"); let crash_at:f64=row.get("crash_at");
        if status=="crashed" {return Json(json!({"crashed":true,"id":round_id,"crash_at":crash_at})).into_response();}
        if tokio::time::Instant::now()>=deadline {return Json(json!({"crashed":false})).into_response();}
        let _=current;
        // Avoid holding a DB connection while waiting.
        let delay=if status=="waiting" {(started-now()).clamp(0.05,0.5)} else {((started+crash_at.ln()/0.16-now()).clamp(0.05,0.5))};
        tokio::time::sleep(std::time::Duration::from_secs_f64(delay)).await;
        let _=u.id;
    }
}

async fn wheel(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    let Some(u) = user(&app, &session(&jar)).await? else { return Ok(Redirect::to("/login").into_response()) };
    let ps = prizes(&app.db).await?;
    let colors = ["#d7263d", "#118a4e", "#1d5fd1", "#d98e0b", "#8e2fbf", "#0d8b96"];
    let step = 360.0 / ps.len().max(1) as f64;
    let parts: Vec<String> = (0..ps.len().max(1))
        .map(|i| format!("{} {:.3}deg {:.3}deg", colors[i % 6], i as f64 * step, (i + 1) as f64 * step)).collect();
    let bg = format!("repeating-conic-gradient(#080611 0 2.4deg,transparent 2.4deg {step:.3}deg),conic-gradient({})", parts.join(","));
    let max = ps.iter().map(|p| p.multiplier).fold(0.0, f64::max);
    page(&app, jar, "wheel.html", "Колесо удачи", "/wheel",
        context! { prizes => ps, bg => bg, seq => u.play_seq, max_mult => max.to_string() }).await
}

async fn coinflip_page(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    let Some(u) = user(&app, &session(&jar)).await? else { return Ok(Redirect::to("/login").into_response()) };
    page(&app, jar, "coinflip.html", "Монетка", "/coinflip", context!{seq=>u.play_seq}).await
}

async fn coinflip(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Res {
    let s=session(&jar);
    if f.csrf!=s.csrf { return Ok(fail(StatusCode::BAD_REQUEST,"Страница устарела.")); }
    let Some(u)=user(&app,&s).await? else { return Ok(fail(StatusCode::UNAUTHORIZED,"Войди в аккаунт.")); };
    let Some(stake)=f.stake.parse::<i64>().ok().filter(|v|(1..=100_000).contains(v)) else { return Ok(fail(StatusCode::BAD_REQUEST,"Ставка от 1 до 100 000 ₽.")); };
    if f.side!="red" && f.side!="green" { return Ok(fail(StatusCode::BAD_REQUEST,"Выбери цвет.")); }
    let side=if rand::rngs::OsRng.gen::<bool>() {"red"} else {"green"};
    let won=side==f.side;
    let delta=if won {stake} else {-stake};
    let mut tx=app.db.begin().await?;
    let row=sqlx::query("UPDATE users SET balance=balance+$1,next_play=$2,play_seq=play_seq+1 WHERE id=$3 AND is_banned=0 AND balance::numeric+$1::numeric>=0 AND balance::numeric+$1::numeric<=9223372036854775807 AND next_play<=$4 AND play_seq=$5 RETURNING balance,play_seq")
        .bind(delta).bind(now()+0.8).bind(u.id).bind(now()).bind(f.seq.parse::<i64>().unwrap_or(-1)).fetch_optional(&mut *tx).await?;
    let Some(row)=row else { return Ok(fail(StatusCode::CONFLICT,"Ставка не принята: проверь баланс или обнови страницу.")); };
    let balance:i64=row.get("balance");
    sqlx::query("INSERT INTO coinflips(user_id,stake,won,side,chosen_side,created_at) VALUES($1,$2,$3,$4,$5,$6)")
        .bind(u.id).bind(stake).bind(if won {1} else {0}).bind(side).bind(&f.side).bind(now() as i64).execute(&mut *tx).await?;
    sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) VALUES($1,$2,$3,'coinflip',$4,$1,$5)")
        .bind(u.id).bind(delta).bind(balance).bind(format!("Монетка: {}; ставка {}",if won {"выигрыш"} else {"проигрыш"},stake)).bind(now() as i64).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(Json(json!({"ok":true,"side":side,"balance":balance,"seq":row.get::<i64,_>("play_seq"),"message":format!("{} {} ₽",if won {"Победа! +"} else {"Мимо. −"},money(stake))})).into_response())
}

async fn transfer_money(app:&App, sender:&User, recipient:&str, amount_raw:&str) -> Result<Result<(i64,String),String>,sqlx::Error> {
    let amount=amount_raw.parse::<i64>().ok().filter(|v|(1..=1_000_000).contains(v));
    let Some(amount)=amount else {return Ok(Err("Сумма должна быть от 1 до 1 000 000 ₽.".into()))};
    let mut tx=app.db.begin().await?;
    let to=sqlx::query("SELECT id,username FROM users WHERE lower(username)=lower($1) AND is_banned=0 ORDER BY (username=$1) DESC LIMIT 1")
        .bind(recipient.trim()).fetch_optional(&mut *tx).await?;
    let Some(to)=to else {return Ok(Err("Игрок не найден.".into()))};
    let to_id:i64=to.get("id"); let to_name:String=to.get("username");
    if to_id==sender.id {return Ok(Err("Нельзя подарить деньги самому себе.".into()))}
    let lock_a=sender.id.min(to_id); let lock_b=sender.id.max(to_id);
    sqlx::query("SELECT id FROM users WHERE id IN ($1,$2) ORDER BY id FOR UPDATE").bind(lock_a).bind(lock_b).fetch_all(&mut *tx).await?;
    let debit=sqlx::query("UPDATE users SET balance=balance-$1 WHERE id=$2 AND balance>=$1 RETURNING balance")
        .bind(amount).bind(sender.id).fetch_optional(&mut *tx).await?;
    let Some(sender_balance)=debit else {return Ok(Err("Недостаточно средств.".into()))};
    let credit=sqlx::query("UPDATE users SET balance=balance+$1 WHERE id=$2 AND balance::numeric+$1::numeric<=9223372036854775807 RETURNING balance")
        .bind(amount).bind(to_id).fetch_optional(&mut *tx).await?;
    let Some(recipient_balance)=credit else {return Ok(Err("Не удалось зачислить перевод: баланс получателя достиг лимита.".into()))};
    let ts=now() as i64;
    sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,related_user_id,created_at) VALUES($1,$2,$3,'transfer_out',$4,$1,$5,$6),($5,$2*-1,$7,'transfer_in',$8,$1,$1,$6)")
        .bind(sender.id).bind(-amount).bind(sender_balance.get::<i64,_>("balance")).bind(format!("Перевод игроку {to_name}")).bind(to_id).bind(ts).bind(recipient_balance.get::<i64,_>("balance")).bind(format!("Перевод от игрока {}",sender.username)).execute(&mut *tx).await?;
    sqlx::query("INSERT INTO gift_transfers(sender_id,recipient_id,amount,created_at) VALUES($1,$2,$3,$4)").bind(sender.id).bind(to_id).bind(amount).bind(ts).execute(&mut *tx).await?;
    sqlx::query("INSERT INTO notifications(user_id,title,message,kind,created_at) VALUES($1,'Тебе перевели деньги',$2,'money',$3)")
        .bind(to_id).bind(format!("{} отправил тебе {} ₽",sender.username,money(amount))).bind(ts).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(Ok((sender_balance.get::<i64,_>("balance"),format!("Подарок {} ₽ отправлен игроку {}!",money(amount),to_name))))
}

async fn gift_transfer(State(app):State<App>,jar:PrivateCookieJar,Form(f):Form<Input>)->Response {
    let s=session(&jar); if f.csrf!=s.csrf{return fail(StatusCode::BAD_REQUEST,"Страница устарела.")}
    let sender=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    match transfer_money(&app,&sender,&f.recipient,&f.amount).await {
        Ok(Ok((_balance,msg)))=>{let mut ss=s;ss.flash.push(msg);(save(jar,&ss),Redirect::to("/")).into_response()},
        Ok(Err(msg))=>fail(StatusCode::BAD_REQUEST,&msg),Err(e)=>{eprintln!("transfer: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка перевода.")}
    }
}

async fn chat_gift(State(app):State<App>,jar:PrivateCookieJar,Form(f):Form<Input>)->Response {
    let s=session(&jar); if f.csrf!=s.csrf{return fail(StatusCode::BAD_REQUEST,"Страница устарела.")}
    let sender=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    match transfer_money(&app,&sender,&f.recipient,&f.amount).await {
        Ok(Ok((balance,msg)))=>Json(json!({"ok":true,"balance":balance,"message":msg})).into_response(),
        Ok(Err(msg))=>fail(StatusCode::BAD_REQUEST,&msg),Err(e)=>{eprintln!("transfer: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка перевода.")}
    }
}

async fn redeem_promo(State(app):State<App>,jar:PrivateCookieJar,Form(f):Form<Input>)->Res {
    let s=session(&jar); if f.csrf!=s.csrf{return Ok(fail(StatusCode::BAD_REQUEST,"Страница устарела."))}
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return Ok(r)};
    if limited(&app,format!("promo:{}",u.id),10,300.0){return Ok(fail(StatusCode::TOO_MANY_REQUESTS,"Слишком много попыток. Подожди 5 минут."))}
    let code=f.code.trim().to_ascii_uppercase();
    if code.is_empty()||code.len()>40||!code.bytes().all(|b|b.is_ascii_alphanumeric()){return Ok(fail(StatusCode::BAD_REQUEST,"Промокод некорректен."))}
    let mut tx=app.db.begin().await?;
    let p=sqlx::query("SELECT id,code,amount,max_uses,uses FROM promo WHERE code=$1 AND active=1 FOR UPDATE").bind(&code).fetch_optional(&mut *tx).await?;
    let Some(p)=p else {return Ok(fail(StatusCode::NOT_FOUND,"Промокод не найден или закончился."))};
    let pid:i64=p.get("id"); let amount:i64=p.get("amount");
    if amount<0 || p.get::<i64,_>("max_uses")<1 {return Ok(fail(StatusCode::SERVICE_UNAVAILABLE,"Промокод настроен некорректно."))}
    if p.get::<i64,_>("uses")>=p.get::<i64,_>("max_uses"){return Ok(fail(StatusCode::GONE,"Промокод закончился."))}
    let inserted=sqlx::query("INSERT INTO promo_uses(user_id,promo_id) VALUES($1,$2) ON CONFLICT DO NOTHING").bind(u.id).bind(pid).execute(&mut *tx).await?;
    if inserted.rows_affected()!=1{return Ok(fail(StatusCode::CONFLICT,"Ты уже активировал этот промокод."))}
    let row=sqlx::query("UPDATE users SET balance=balance+$1 WHERE id=$2 AND balance::numeric+$1::numeric<=9223372036854775807 RETURNING balance").bind(amount).bind(u.id).fetch_optional(&mut *tx).await?;
    let Some(row)=row else{return Ok(fail(StatusCode::CONFLICT,"Баланс достиг максимального значения."))};
    sqlx::query("UPDATE promo SET uses=uses+1 WHERE id=$1").bind(pid).execute(&mut *tx).await?;
    sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) VALUES($1,$2,$3,'promo',$4,$1,$5)")
        .bind(u.id).bind(amount).bind(row.get::<i64,_>("balance")).bind(format!("Промокод {code}")).bind(now() as i64).execute(&mut *tx).await?;
    tx.commit().await?;
    let mut ss=s;ss.flash.push(format!("Начислено {} ₽.",money(amount)));Ok((save(jar,&ss),Redirect::to("/")).into_response())
}

fn fail(code: StatusCode, msg: &str) -> Response { (code, Json(json!({"ok": false, "message": msg}))).into_response() }

async fn spin(State(app): State<App>, jar: PrivateCookieJar, Form(f): Form<Input>) -> Res {
    let s = session(&jar);
    if f.csrf != s.csrf { return Ok(fail(StatusCode::BAD_REQUEST, "Страница устарела. Обнови её и попробуй снова.")); }
    let Some(u) = user(&app, &s).await? else { return Ok(fail(StatusCode::UNAUTHORIZED, "Войди в аккаунт.")) };
    let Some(stake) = f.stake.parse::<i64>().ok().filter(|x| (1..=100_000).contains(x)) else {
        return Ok(fail(StatusCode::BAD_REQUEST, "Ставка от 1 до 100 000 ₽."));
    };
    let ps = prizes(&app.db).await?;
    // Treat prize configuration as untrusted operational data. Invalid weights or
    // multipliers must never reach the random sampler or monetary calculation.
    if ps.is_empty() || ps.iter().any(|p|
        !p.weight.is_finite() || p.weight <= 0.0 ||
        !p.multiplier.is_finite() || p.multiplier < 0.0) {
        return Ok(fail(StatusCode::SERVICE_UNAVAILABLE, "Колесо временно недоступно."));
    }
    let Ok(dist) = WeightedIndex::new(ps.iter().map(|p| p.weight)) else {
        return Ok(fail(StatusCode::SERVICE_UNAVAILABLE, "Колесо временно недоступно."));
    };
    let i = dist.sample(&mut rand::rngs::OsRng);
    let raw_payout = (stake as f64) * ps[i].multiplier;
    if !raw_payout.is_finite() || raw_payout < 0.0 || raw_payout > i64::MAX as f64 {
        return Ok(fail(StatusCode::SERVICE_UNAVAILABLE, "Некорректная настройка выплаты. Обратись к администратору."));
    }
    let payout = raw_payout.round_ties_even() as i64;
    let label = format!("x{}", ps[i].multiplier);
    let mut tx = app.db.begin().await?;
    let row = sqlx::query("UPDATE users SET balance=balance-$1+$2,next_play=$3,play_seq=play_seq+1
        WHERE id=$4 AND is_banned=0 AND balance>=$1
          AND balance::numeric - $1::numeric + $2::numeric <= 9223372036854775807
          AND next_play<=$5 AND play_seq=$6 RETURNING balance,play_seq")
        .bind(stake).bind(payout).bind(now() + 1.0).bind(u.id).bind(now()).bind(f.seq.parse::<i64>().unwrap_or(-1))
        .fetch_optional(&mut *tx).await?;
    let Some(row) = row else { return Ok(fail(StatusCode::CONFLICT, "Ставка не принята: проверь баланс или обнови страницу.")) };
    let balance: i64 = row.get("balance");
    sqlx::query("INSERT INTO spins(user_id,prize_label,amount,stake,created_at) VALUES($1,$2,$3,$4,$5)")
        .bind(u.id).bind(&label).bind(payout).bind(stake).bind(now() as i64).execute(&mut *tx).await?;
    sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at)
        VALUES($1,$2,$3,'wheel',$4,$1,$5)").bind(u.id).bind(payout - stake).bind(balance)
        .bind(format!("Колесо: {label}; ставка {stake}, выплата {payout}")).bind(now() as i64).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(Json(json!({"ok": true, "index": i, "id": ps[i].id, "balance": balance, "seq": row.get::<i64, _>("play_seq"),
        "message": format!("{label}: выплата {} ₽", money(payout))})).into_response())
}

fn censor_message(message: &str) -> String {
    let mut out = message.to_lowercase();
    for word in ["хуй", "пизд", "еб", "бля", "сука", "fuck", "shit"] {
        out = out.replace(word, "****");
    }
    out
}

fn public_role(username: &str, role: &str) -> String {
    let secret = std::env::var("SECRET_ADMIN_LOGIN").unwrap_or_default();
    if !secret.trim().is_empty() && username.eq_ignore_ascii_case(secret.trim()) { "user".to_owned() }
    else { role.to_owned() }
}

fn money(v: i64) -> String {
    let d = v.unsigned_abs().to_string();
    let mut out = String::from(if v < 0 { "-" } else { "" });
    for (i, c) in d.chars().enumerate() {
        if i > 0 && (d.len() - i) % 3 == 0 { out.push(' '); }
        out.push(c);
    }
    out
}


#[derive(Deserialize)]
struct ChatInput { #[serde(rename="_csrf", default)] csrf: String, #[serde(default)] message: String }
#[derive(Deserialize)]
struct SettingsInput { #[serde(rename="_csrf", default)] csrf: String, #[serde(default)] censor_enabled: Option<String> }

async fn require_user(app: &App, jar: &PrivateCookieJar) -> Result<User, Response> {
    match user(app, &session(jar)).await {
        Ok(Some(u)) => Ok(u),
        Ok(None) => Err(fail(StatusCode::UNAUTHORIZED, "Войди в аккаунт.")),
        Err(e) => { eprintln!("db: {e}"); Err(fail(StatusCode::INTERNAL_SERVER_ERROR, "Внутренняя ошибка сервера.")) }
    }
}

fn date_fmt(timestamp: i64, format: &str) -> String {
    chrono::DateTime::from_timestamp(timestamp, 0)
        .map(|value| value.format(format).to_string())
        .unwrap_or_else(|| "—".to_owned())
}

async fn profile_api(State(app): State<App>, jar: PrivateCookieJar, axum::extract::Path(username): axum::extract::Path<String>) -> Response {
    let viewer = match require_user(&app, &jar).await { Ok(u) => u, Err(r) => return r };
    let p = match sqlx::query("SELECT id,username,balance,created_at,role FROM users WHERE lower(username)=lower($1) AND is_banned=0")
        .bind(username).fetch_optional(&app.db).await { Ok(Some(r)) => r, Ok(None) => return fail(StatusCode::NOT_FOUND,"Игрок не найден."), Err(e)=>{eprintln!("db: {e}");return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")} };
    let id: i64=p.get("id");
    let mut games: Vec<serde_json::Value> = Vec::new();
    if let Ok(rows)=sqlx::query("SELECT prize_label AS detail,amount-stake AS delta,created_at FROM spins WHERE user_id=$1 ORDER BY id DESC LIMIT 12").bind(id).fetch_all(&app.db).await {
        for r in rows {
            let delta:i64=r.get("delta"); let ts:i64=r.get("created_at");
            games.push(json!({"title":"Колесо","detail":r.get::<String,_>("detail"),"result":format!("{}{} ₽",if delta>=0 {"+"} else {""},money(delta)),"positive":delta>=0,"ts":ts,"date":date_fmt(ts,"%d.%m.%Y %H:%M")}));
        }
    }
    if let Ok(rows)=sqlx::query("SELECT stake,won,created_at FROM coinflips WHERE user_id=$1 ORDER BY id DESC LIMIT 12").bind(id).fetch_all(&app.db).await {
        for r in rows {
            let stake:i64=r.get("stake"); let won=r.get::<i32,_>("won")!=0; let ts:i64=r.get("created_at");
            games.push(json!({"title":"Монетка","detail":format!("Ставка {} ₽",money(stake)),"result":format!("{}{} ₽",if won {"+"} else {"−"},money(stake)),"positive":won,"ts":ts,"date":date_fmt(ts,"%d.%m.%Y %H:%M")}));
        }
    }
    if let Ok(rows)=sqlx::query("SELECT b.stake,b.status,b.payout,b.created_at,r.id AS round_id FROM crash_bets b JOIN crash_rounds r ON r.id=b.round_id WHERE b.user_id=$1 ORDER BY b.id DESC LIMIT 12").bind(id).fetch_all(&app.db).await {
        for r in rows {
            let stake:i64=r.get("stake"); let payout:i64=r.get("payout"); let won=r.get::<String,_>("status")=="won"; let ts:i64=r.get("created_at");
            let result=if won {format!("+{} ₽",money(payout))} else {format!("Проигрыш −{} ₽",money(stake))};
            games.push(json!({"title":"Crash","detail":format!("Раунд #{} · ставка {} ₽",r.get::<i64,_>("round_id"),money(stake)),"result":result,"positive":won,"ts":ts,"date":date_fmt(ts,"%d.%m.%Y %H:%M")}));
        }
    }
    games.sort_by_key(|game| std::cmp::Reverse(game["ts"].as_i64().unwrap_or(0)));
    games.truncate(20);
    let player_name:String=p.get("username"); let player_role:String=p.get("role");
    Json(json!({"ok":true,"role":public_role(&player_name,&player_role),"username":player_name,"balance":p.get::<i64,_>("balance"),"joined":date_fmt(p.get::<i64,_>("created_at"),"%d.%m.%Y"),"is_me":viewer.id==id,"games":games})).into_response()
}

async fn leaderboard_api(State(app): State<App>, jar: PrivateCookieJar) -> Response {
    if let Err(r)=require_user(&app,&jar).await { return r; }
    let money=sqlx::query("SELECT id,username,balance,role FROM users WHERE is_banned=0 ORDER BY balance DESC,id LIMIT 50").fetch_all(&app.db).await;
    let wins=sqlx::query("SELECT u.id,u.username,u.role,COALESCE(s.total,0)+COALESCE(f.total,0)+COALESCE(b.total,0) AS total_winnings FROM users u LEFT JOIN (SELECT user_id,SUM(amount) total FROM spins WHERE amount>stake GROUP BY user_id) s ON s.user_id=u.id LEFT JOIN (SELECT user_id,SUM(stake*2) total FROM coinflips WHERE won=1 GROUP BY user_id) f ON f.user_id=u.id LEFT JOIN (SELECT user_id,SUM(payout) total FROM crash_bets WHERE status='won' GROUP BY user_id) b ON b.user_id=u.id WHERE u.is_banned=0 ORDER BY total_winnings DESC,u.id LIMIT 50").fetch_all(&app.db).await;
    match (money,wins) { (Ok(m),Ok(w)) => {
        let map=|r:sqlx::postgres::PgRow| json!({"id":r.get::<i64,_>("id"),"username":r.get::<String,_>("username"),"role":r.get::<String,_>("role"),"value":r.try_get::<i64,_>("balance").or_else(|_|r.try_get::<i64,_>("total_winnings")).unwrap_or(0)});
        Json(json!({"ok":true,"balance":m.into_iter().map(map).collect::<Vec<_>>(),"winnings":w.into_iter().map(map).collect::<Vec<_>>()})).into_response()
    },(Err(e),_)|(_,Err(e))=>{eprintln!("db: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")} }
}

async fn notifications_api(State(app): State<App>, jar: PrivateCookieJar) -> Response {
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    match sqlx::query("SELECT id,title,message,kind,created_at,read_at FROM notifications WHERE user_id=$1 ORDER BY id DESC LIMIT 100").bind(u.id).fetch_all(&app.db).await {
        Ok(rows)=>Json(json!({"ok":true,"items":rows.into_iter().map(|r|json!({"id":r.get::<i64,_>("id"),"title":r.get::<String,_>("title"),"message":r.get::<String,_>("message"),"kind":r.get::<String,_>("kind"),"created_at":r.get::<i64,_>("created_at"),"read":r.get::<Option<i64>,_>("read_at").is_some()})).collect::<Vec<_>>()})).into_response(),
        Err(e)=>{eprintln!("db: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}
    }
}

async fn leaderboard_page(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    if let Err(r) = require_user(&app, &jar).await { return Ok(r); }
    let secret = std::env::var("SECRET_ADMIN_LOGIN").unwrap_or_default().trim().to_lowercase();
    let money = sqlx::query("SELECT id,username,balance,role FROM users WHERE is_banned=0 AND ($1='' OR lower(username)<>$1) ORDER BY balance DESC,id LIMIT 50")
        .bind(&secret).fetch_all(&app.db).await?;
    let wins = sqlx::query("SELECT u.id,u.username,u.role,COALESCE(s.total,0)+COALESCE(f.total,0)+COALESCE(b.total,0) AS total_winnings FROM users u LEFT JOIN (SELECT user_id,SUM(amount) total FROM spins WHERE amount>stake GROUP BY user_id) s ON s.user_id=u.id LEFT JOIN (SELECT user_id,SUM(stake::numeric*2)::bigint total FROM coinflips WHERE won=1 GROUP BY user_id) f ON f.user_id=u.id LEFT JOIN (SELECT user_id,SUM(payout) total FROM crash_bets WHERE status='won' GROUP BY user_id) b ON b.user_id=u.id WHERE u.is_banned=0 AND ($1='' OR lower(u.username)<>$1) ORDER BY total_winnings DESC,u.id LIMIT 50")
        .bind(&secret).fetch_all(&app.db).await?;
    let money = money.iter().map(|r| json!({"id":r.get::<i64,_>("id"),"username":r.get::<String,_>("username"),"balance":r.get::<i64,_>("balance"),"role":r.get::<String,_>("role")})).collect::<Vec<_>>();
    let wins = wins.iter().map(|r| json!({"id":r.get::<i64,_>("id"),"username":r.get::<String,_>("username"),"value":r.get::<Option<i64>,_>("total_winnings").unwrap_or(0),"role":r.get::<String,_>("role")})).collect::<Vec<_>>();
    page(&app, jar, "leaderboard.html", "Таблица лидеров", "/leaderboard", context!{money=>money,wins=>wins}).await
}

async fn notifications_page(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    let u = match require_user(&app, &jar).await { Ok(u)=>u, Err(r)=>return Ok(r) };
    let mut tx = app.db.begin().await?;
    let rows = sqlx::query("SELECT id,title,message,kind,created_at FROM notifications WHERE user_id=$1 ORDER BY id DESC LIMIT 100")
        .bind(u.id).fetch_all(&mut *tx).await?;
    sqlx::query("UPDATE notifications SET read_at=$1 WHERE user_id=$2 AND read_at IS NULL")
        .bind(now() as i64).bind(u.id).execute(&mut *tx).await?;
    tx.commit().await?;
    let items = rows.iter().map(|r| json!({"title":r.get::<String,_>("title"),"message":r.get::<String,_>("message"),"kind":r.get::<String,_>("kind"),"created_at":r.get::<i64,_>("created_at")})).collect::<Vec<_>>();
    page(&app, jar, "notifications.html", "Уведомления", "/notifications", context!{items=>items}).await
}

async fn settings_page(State(app): State<App>, jar: PrivateCookieJar) -> Res {
    let u = match require_user(&app, &jar).await { Ok(u)=>u, Err(r)=>return Ok(r) };
    let enabled = sqlx::query_scalar::<_,i32>("SELECT censor_enabled FROM chat_preferences WHERE user_id=$1")
        .bind(u.id).fetch_optional(&app.db).await?.unwrap_or(0) != 0;
    page(&app, jar, "settings.html", "Настройки профиля", "/settings", context!{enabled=>enabled}).await
}

async fn profile_view(State(app): State<App>, jar: PrivateCookieJar, axum::extract::Path(user_id): axum::extract::Path<i64>) -> Res {
    if let Err(r) = require_user(&app, &jar).await { return Ok(r); }
    let player = sqlx::query("SELECT id,username,balance,created_at,role FROM users WHERE id=$1 AND is_banned=0")
        .bind(user_id).fetch_optional(&app.db).await?;
    let Some(player) = player else { return Ok((StatusCode::NOT_FOUND, "Игрок не найден.").into_response()) };
    let username:String=player.get("username");
    let mut games=Vec::new();
    let rows=sqlx::query("SELECT prize_label AS detail,amount-stake AS delta,created_at FROM spins WHERE user_id=$1 ORDER BY id DESC LIMIT 12")
        .bind(user_id).fetch_all(&app.db).await?;
    for r in rows { games.push(json!({"game":"Колесо","detail":r.get::<String,_>("detail"),"result":r.get::<i64,_>("delta"),"created_at":r.get::<i64,_>("created_at")})); }
    let rows=sqlx::query("SELECT stake,won,created_at FROM coinflips WHERE user_id=$1 ORDER BY id DESC LIMIT 12")
        .bind(user_id).fetch_all(&app.db).await?;
    for r in rows { let stake:i64=r.get("stake"); let won:i32=r.get("won"); games.push(json!({"game":"Монетка","detail":format!("Ставка {} ₽",stake),"result":if won!=0 {stake} else {-stake},"created_at":r.get::<i64,_>("created_at")})); }
    let rows=sqlx::query("SELECT b.stake,b.status,b.payout,b.created_at,r.id AS round_id FROM crash_bets b JOIN crash_rounds r ON r.id=b.round_id WHERE b.user_id=$1 ORDER BY b.id DESC LIMIT 12")
        .bind(user_id).fetch_all(&app.db).await?;
    for r in rows { games.push(json!({"game":"Crash","detail":format!("Раунд #{}",r.get::<i64,_>("round_id")),"result":if r.get::<String,_>("status")=="won" {r.get::<i64,_>("payout")} else {-r.get::<i64,_>("stake")},"created_at":r.get::<i64,_>("created_at")})); }
    games.sort_by_key(|g| std::cmp::Reverse(g["created_at"].as_i64().unwrap_or(0)));
    let role=public_role(&username,&player.get::<String,_>("role"));
    let public_player=json!({"id":player.get::<i64,_>("id"),"username":username,"balance":player.get::<i64,_>("balance"),"created_at":player.get::<i64,_>("created_at"),"role":role});
    page(&app, jar, "profile.html", "Профиль игрока", "/profile-view", context!{player=>public_player,games=>games}).await
}

async fn settings_get(State(app):State<App>,jar:PrivateCookieJar)->Response {
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    match sqlx::query_scalar::<_,i32>("SELECT censor_enabled FROM chat_preferences WHERE user_id=$1").bind(u.id).fetch_optional(&app.db).await {
        Ok(v)=>Json(json!({"ok":true,"censor_enabled":v.unwrap_or(0)!=0})).into_response(),Err(e)=>{eprintln!("db: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}
    }
}
async fn settings_post(State(app):State<App>,jar:PrivateCookieJar,Form(f):Form<SettingsInput>)->Response {
    let s=session(&jar); if f.csrf!=s.csrf{return fail(StatusCode::BAD_REQUEST,"Страница устарела.")}
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r}; let enabled=if f.censor_enabled.as_deref()==Some("1"){1}else{0};
    match sqlx::query("INSERT INTO chat_preferences(user_id,censor_enabled) VALUES($1,$2) ON CONFLICT(user_id) DO UPDATE SET censor_enabled=EXCLUDED.censor_enabled").bind(u.id).bind(enabled).execute(&app.db).await {
        Ok(_)=>{let mut session_state=s; session_state.flash.push("Настройки чата сохранены.".into()); (save(jar,&session_state),Redirect::to("/settings")).into_response()},
        Err(e)=>{eprintln!("db: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}
    }
}
async fn chat_messages_api(State(app):State<App>,jar:PrivateCookieJar,uri:Uri)->Response {
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    let after=uri.query().and_then(|q|q.split('&').find_map(|p|p.strip_prefix("after=")?.parse::<i64>().ok())).unwrap_or(0).max(0);
    let censor=sqlx::query_scalar::<_,i32>("SELECT censor_enabled FROM chat_preferences WHERE user_id=$1").bind(u.id).fetch_optional(&app.db).await.ok().flatten().unwrap_or(0)!=0;
    match sqlx::query("SELECT m.id,m.message,m.created_at,u.username,u.role,u.is_admin FROM chat_messages m JOIN users u ON u.id=m.user_id WHERE m.id>$1 ORDER BY m.id DESC LIMIT 60").bind(after).fetch_all(&app.db).await {
        Ok(rows)=>Json(json!({"ok":true,"messages":rows.into_iter().rev().map(|r|{let original:String=r.get("message"); let msg=if censor { censor_message(&original) } else { original }; json!({"id":r.get::<i64,_>("id"),"message":msg,"created_at":r.get::<i64,_>("created_at"),"username":r.get::<String,_>("username"),"role":public_role(r.get::<String,_>("username").as_str(),r.get::<String,_>("role").as_str()),"is_admin":r.get::<i32,_>("is_admin")!=0 && public_role(r.get::<String,_>("username").as_str(),"admin")=="admin"})}).collect::<Vec<_>>()})).into_response(),
        Err(e)=>{eprintln!("db: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}
    }
}
async fn chat_send_api(State(app):State<App>,jar:PrivateCookieJar,Form(f):Form<ChatInput>)->Response {
    let s=session(&jar); if f.csrf!=s.csrf{return fail(StatusCode::BAD_REQUEST,"Страница устарела.")}
    let u=match require_user(&app,&jar).await {Ok(u)=>u,Err(r)=>return r};
    if limited(&app,format!("chat:{}",u.id),6,10.0){return fail(StatusCode::TOO_MANY_REQUESTS,"Слишком часто. Подожди немного.");}
    let msg=f.message.split_whitespace().collect::<Vec<_>>().join(" ");
    if msg.is_empty()||msg.chars().count()>300{return fail(StatusCode::BAD_REQUEST,"Сообщение должно содержать от 1 до 300 символов.")}
    // Resolve display preferences before inserting, so a failed preference
    // lookup cannot return an error after the message has already been saved.
    let censor=match sqlx::query_scalar::<_,i32>("SELECT censor_enabled FROM chat_preferences WHERE user_id=$1")
        .bind(u.id).fetch_optional(&app.db).await {
            Ok(value)=>value.unwrap_or(0)!=0,
            Err(e)=>{eprintln!("chat preference: {e}");return fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.");}
        };
    let created_at=now() as i64;
    let inserted=sqlx::query("INSERT INTO chat_messages(user_id,message,created_at) VALUES($1,$2,$3) RETURNING id")
        .bind(u.id).bind(&msg).bind(created_at).fetch_one(&app.db).await;
    match inserted {
        Ok(row)=>{
            let username=u.username.clone();
            let role=public_role(&username,&u.role);
            let is_admin=role_rank(&u.role)>=2 && role!="user";
            Json(json!({"ok":true,"message":{"id":row.get::<i64,_>("id"),"message":if censor {censor_message(&msg)} else {msg},"created_at":created_at,"username":username,"role":role,"is_admin":is_admin}})).into_response()
        },
        Err(e)=>{eprintln!("db: {e}");fail(StatusCode::INTERNAL_SERVER_ERROR,"Ошибка базы данных.")}
    }
}


#[derive(Deserialize, Default)]
struct AdminInput {
    #[serde(rename = "_csrf", default)] csrf: String,
    #[serde(default)] action: String,
    #[serde(default)] uid: i64,
    #[serde(default)] mid: i64,
    #[serde(default)] amount: i64,
    #[serde(default)] title: String,
    #[serde(default)] message: String,
    #[serde(default)] recipient: String,
    #[serde(default)] role: String,
    #[serde(default)] code: String,
    #[serde(default)] label: String,
    #[serde(default)] limit: i64,
    #[serde(default)] pid: i64,
    #[serde(default)] id: i64,
    #[serde(default)] multiplier: f64,
    #[serde(default)] chance: f64,
}

#[derive(Serialize, sqlx::FromRow)]
struct AdminUser { id: i64, username: String, balance: i64, role: String, is_banned: i32 }
#[derive(Serialize, sqlx::FromRow)]
struct AdminChat { id: i64, username: String, role: String, message: String, created_at: i64 }
#[derive(Serialize, sqlx::FromRow)]
struct AdminPromo { id: i64, code: String, amount: i64, max_uses: i64, uses: i64, active: i32 }
#[derive(Serialize, sqlx::FromRow)]
struct AdminPrize { id: i64, label: String, multiplier: f64, weight: f64, active: i32 }
#[derive(Serialize)]
struct AdminStats { users: i64, online: i64, spins: i64, coinflips: i64, balance: i64 }

fn role_rank(role: &str) -> i32 { match role { "moderator" => 1, "admin" => 2, "owner" => 3, _ => 0 } }

async fn admin_page(State(app): State<App>, jar: PrivateCookieJar, Form(input): Form<AdminInput>) -> Res {
    // POST handler: every mutating action is CSRF-protected and role-gated.
    let s = session(&jar);
    if input.csrf != s.csrf { return Ok(fail(StatusCode::BAD_REQUEST, "Страница устарела. Обнови её.")); }
    let Some(me) = user(&app, &s).await? else { return Ok(Redirect::to("/login").into_response()) };
    if role_rank(&me.role) < 1 { return Ok(fail(StatusCode::FORBIDDEN, "Недостаточно прав.")); }
    let admin = role_rank(&me.role) >= 2;
    let mut tx = app.db.begin().await?;
    match input.action.as_str() {
        "chat_del" if role_rank(&me.role) >= 1 => {
            sqlx::query("DELETE FROM chat_messages WHERE id=$1").bind(input.mid).execute(&mut *tx).await?;
        }
        "ban" | "unban" if admin => {
            let target = sqlx::query("SELECT id,role FROM users WHERE id=$1 FOR UPDATE").bind(input.uid).fetch_optional(&mut *tx).await?;
            if let Some(t) = target {
                let target_role: String = t.get("role");
                if input.uid != me.id && role_rank(&target_role) < role_rank(&me.role) {
                    sqlx::query("UPDATE users SET is_banned=$1,session_version=session_version+1 WHERE id=$2")
                        .bind(if input.action == "ban" { 1_i32 } else { 0_i32 }).bind(input.uid).execute(&mut *tx).await?;
                } else { tx.rollback().await?; return Ok(fail(StatusCode::FORBIDDEN, "Нельзя менять статус этого аккаунта.")); }
            }
        }
        "balance" if admin => {
            if input.amount == 0 || input.amount.unsigned_abs() > 1_000_000 { tx.rollback().await?; return Ok(fail(StatusCode::BAD_REQUEST, "Сумма должна быть от -1 000 000 до 1 000 000, кроме нуля.")); }
            let before: Option<i64> = sqlx::query_scalar("SELECT balance FROM users WHERE id=$1 AND role <> 'owner' FOR UPDATE")
                .bind(input.uid).fetch_optional(&mut *tx).await?;
            if let Some(before) = before {
                let after: i64 = sqlx::query_scalar("UPDATE users SET balance=GREATEST(0,balance+$1) WHERE id=$2 AND balance::numeric+$1::numeric<=9223372036854775807 RETURNING balance")
                    .bind(input.amount).bind(input.uid).fetch_one(&mut *tx).await?;
                let delta = after.saturating_sub(before);
                sqlx::query("INSERT INTO balance_transactions(user_id,delta,balance_after,source,description,actor_user_id,created_at) VALUES($1,$2,$3,'admin_adjust','Изменение баланса администратором',$4,$5)")
                    .bind(input.uid).bind(delta).bind(after).bind(me.id).bind(now() as i64).execute(&mut *tx).await?;
                sqlx::query("INSERT INTO notifications(user_id,title,message,kind,created_at) VALUES($1,'Изменение баланса','Администратор изменил твой баланс.','money',$2)")
                    .bind(input.uid).bind(now() as i64).execute(&mut *tx).await?;
            }
        }
        "promo" if admin => {
            let code = input.code.trim().to_ascii_uppercase();
            if code.is_empty() || code.len() > 40 || !code.bytes().all(|b| b.is_ascii_alphanumeric())
                || !(0..=10_000_000).contains(&input.amount) || !(1..=1_000_000).contains(&input.limit) {
                tx.rollback().await?; return Ok(fail(StatusCode::BAD_REQUEST, "Проверь код, сумму и лимит промокода."));
            }
            let result = sqlx::query("INSERT INTO promo(code,amount,max_uses) VALUES($1,$2,$3) ON CONFLICT(code) DO NOTHING")
                .bind(code).bind(input.amount).bind(input.limit).execute(&mut *tx).await?;
            if result.rows_affected() != 1 { tx.rollback().await?; return Ok(fail(StatusCode::CONFLICT, "Такой промокод уже существует.")); }
        }
        "promo_toggle" if admin => {
            sqlx::query("UPDATE promo SET active=1-active WHERE id=$1").bind(input.pid).execute(&mut *tx).await?;
        }
        "promo_delete" if admin => {
            sqlx::query("DELETE FROM promo_uses WHERE promo_id=$1").bind(input.pid).execute(&mut *tx).await?;
            sqlx::query("DELETE FROM promo WHERE id=$1").bind(input.pid).execute(&mut *tx).await?;
        }
        "role" if me.role == "owner" => {
            if !matches!(input.role.as_str(), "user" | "moderator" | "admin") || input.uid == me.id {
                tx.rollback().await?; return Ok(fail(StatusCode::FORBIDDEN, "Эту роль назначить нельзя."));
            }
            let secret_login = std::env::var("SECRET_ADMIN_LOGIN").unwrap_or_default().trim().to_lowercase();
            let result = sqlx::query("UPDATE users SET role=$1,is_admin=$2,session_version=session_version+1 WHERE id=$3 AND role<>'owner' AND lower(username)<>$4")
                .bind(&input.role).bind(if input.role == "admin" { 1_i32 } else { 0_i32 }).bind(input.uid).bind(secret_login)
                .execute(&mut *tx).await?;
            if result.rows_affected() != 1 { tx.rollback().await?; return Ok(fail(StatusCode::FORBIDDEN, "Аккаунт не найден или защищён.")); }
        }
        "prize" if me.role == "owner" => {
            let label = input.label.trim();
            if label.is_empty() || label.chars().count() > 40 || !input.multiplier.is_finite() || !(0.0..=1000.0).contains(&input.multiplier)
                || !input.chance.is_finite() || !(0.01..=100.0).contains(&input.chance) {
                tx.rollback().await?; return Ok(fail(StatusCode::BAD_REQUEST, "Проверь название, множитель и шанс."));
            }
            sqlx::query("INSERT INTO prizes(label,amount,multiplier,weight,active) VALUES($1,0,$2,$3,1)")
                .bind(label).bind(input.multiplier).bind(input.chance).execute(&mut *tx).await?;
        }
        "chance" if me.role == "owner" => {
            if !input.chance.is_finite() || !(0.01..=100.0).contains(&input.chance) {
                tx.rollback().await?; return Ok(fail(StatusCode::BAD_REQUEST, "Шанс должен быть от 0,01 до 100."));
            }
            sqlx::query("UPDATE prizes SET weight=$1 WHERE id=$2").bind(input.chance).bind(input.id).execute(&mut *tx).await?;
        }
        "toggle" if me.role == "owner" => {
            sqlx::query("UPDATE prizes SET active=1-active WHERE id=$1").bind(input.id).execute(&mut *tx).await?;
        }
        "delete_prize" if me.role == "owner" => {
            sqlx::query("DELETE FROM prizes WHERE id=$1").bind(input.id).execute(&mut *tx).await?;
        }
        "notify" if admin => {
            let title = input.title.trim(); let message = input.message.trim();
            if title.is_empty() || title.chars().count() > 80 || message.is_empty() || message.chars().count() > 500 {
                tx.rollback().await?; return Ok(fail(StatusCode::BAD_REQUEST, "Заголовок: до 80 символов, текст: до 500."));
            }
            if input.recipient.trim().is_empty() {
                sqlx::query("INSERT INTO notifications(user_id,title,message,kind,created_at) SELECT id,$1,$2,'admin',$3 FROM users WHERE is_banned=0")
                    .bind(title).bind(message).bind(now() as i64).execute(&mut *tx).await?;
            } else {
                let target: Option<i64> = sqlx::query_scalar("SELECT id FROM users WHERE lower(username)=lower($1)").bind(input.recipient.trim()).fetch_optional(&mut *tx).await?;
                if let Some(uid) = target { sqlx::query("INSERT INTO notifications(user_id,title,message,kind,created_at) VALUES($1,$2,$3,'admin',$4)").bind(uid).bind(title).bind(message).bind(now() as i64).execute(&mut *tx).await?; }
                else { tx.rollback().await?; return Ok(fail(StatusCode::NOT_FOUND, "Пользователь не найден.")); }
            }
        }
        _ => { tx.rollback().await?; return Ok(fail(StatusCode::FORBIDDEN, "Операция недоступна для твоей роли.")); }
    }
    tx.commit().await?;
    Ok(Redirect::to("/admin").into_response())
}

async fn admin_get(State(app): State<App>, jar: PrivateCookieJar, Query(params): Query<HashMap<String, String>>) -> Res {
    let s = session(&jar);
    let Some(me) = user(&app, &s).await? else { return Ok(Redirect::to("/login").into_response()) };
    if role_rank(&me.role) < 1 { return Ok(StatusCode::FORBIDDEN.into_response()); }
    // Axum decodes application/x-www-form-urlencoded query parameters, including spaces and UTF-8.
    let search = params.get("q").map(String::as_str).unwrap_or("").trim();
    let search: String = search.chars().take(30).collect();
    let users: Vec<AdminUser> = if role_rank(&me.role) >= 2 {
        sqlx::query_as("SELECT id,username,balance,role,is_banned FROM users WHERE strpos(lower(username),lower($1))>0 ORDER BY id DESC LIMIT 100")
            .bind(&search).fetch_all(&app.db).await?
    } else { Vec::new() };
    let chat: Vec<AdminChat> = sqlx::query_as("SELECT m.id,u.username,u.role,m.message,m.created_at FROM chat_messages m JOIN users u ON u.id=m.user_id ORDER BY m.id DESC LIMIT 50").fetch_all(&app.db).await?;
    let (promos, prizes): (Vec<AdminPromo>, Vec<AdminPrize>) = if role_rank(&me.role) >= 2 {
        (sqlx::query_as("SELECT id,code,amount,max_uses,uses,active FROM promo ORDER BY id DESC LIMIT 100").fetch_all(&app.db).await?,
         sqlx::query_as("SELECT id,label,multiplier,weight,active FROM prizes ORDER BY id").fetch_all(&app.db).await?)
    } else { (Vec::new(), Vec::new()) };
    let stats = AdminStats {
        users: sqlx::query_scalar("SELECT COUNT(*) FROM users").fetch_one(&app.db).await?,
        online: sqlx::query_scalar("SELECT COUNT(*) FROM online_visitors WHERE last_seen>$1").bind(now() as i64-90).fetch_one(&app.db).await?,
        spins: sqlx::query_scalar("SELECT COUNT(*) FROM spins").fetch_one(&app.db).await?,
        coinflips: sqlx::query_scalar("SELECT COUNT(*) FROM coinflips").fetch_one(&app.db).await?,
        balance: sqlx::query_scalar("SELECT COALESCE(SUM(balance),0) FROM users").fetch_one(&app.db).await?,
    };
    page(&app, jar, "admin.html", "Админ-панель", "/admin", context! { users => users, chat => chat, promos => promos, prizes => prizes, stats => stats, role => me.role }).await
}



fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    let mut diff = a.len() ^ b.len();
    let n = a.len().max(b.len());
    for i in 0..n {
        diff |= usize::from(*a.get(i).unwrap_or(&0) ^ *b.get(i).unwrap_or(&0));
    }
    diff == 0
}

async fn telegram_api(token: &str, method: &str, payload: serde_json::Value) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(8))
        .https_only(true)
        .build()?;
    let response = client.post(format!("https://api.telegram.org/bot{token}/{method}"))
        .json(&payload).send().await?;
    let status = response.status();
    let body: serde_json::Value = response.json().await?;
    if !status.is_success() || body.get("ok").and_then(|v| v.as_bool()) != Some(true) {
        return Err("Telegram API rejected request".into());
    }
    Ok(())
}

async fn telegram_webhook(headers: HeaderMap, Json(update): Json<serde_json::Value>) -> Response {
    let token = std::env::var("TELEGRAM_BOT_TOKEN").unwrap_or_default();
    let secret = std::env::var("TELEGRAM_WEBHOOK_SECRET").unwrap_or_default();
    if token.is_empty() { return StatusCode::NOT_FOUND.into_response(); }
    if secret.is_empty() { return StatusCode::FORBIDDEN.into_response(); }
    let supplied = headers.get("X-Telegram-Bot-Api-Secret-Token").and_then(|v| v.to_str().ok()).unwrap_or("");
    if !constant_time_eq(supplied.as_bytes(), secret.as_bytes()) { return StatusCode::FORBIDDEN.into_response(); }

    let message = update.get("message");
    let chat_id = message.and_then(|m| m.get("chat")).and_then(|c| c.get("id"));
    let text = message.and_then(|m| m.get("text")).and_then(|v| v.as_str()).unwrap_or("").trim();
    let Some(chat_id) = chat_id.filter(|v| v.is_i64() || v.is_u64()) else {
        return Json(json!({"ok": true})).into_response();
    };
    let payload = if text == "/start" || text.starts_with("/start@") {
        let public_url = std::env::var("TELEGRAM_PUBLIC_URL").unwrap_or_default();
        if !public_url.starts_with("https://") { return Json(json!({"ok": true})).into_response(); }
        json!({
            "chat_id": chat_id,
            "text": "Добро пожаловать в RADMAIL SPIN! Нажми кнопку, чтобы открыть игру.",
            "reply_markup": {"inline_keyboard": [[{"text":"Открыть RADMAIL SPIN","web_app":{"url":public_url}}]]}
        })
    } else if text == "/help" {
        json!({"chat_id":chat_id,"text":"Нажми /start, чтобы получить кнопку запуска RADMAIL SPIN."})
    } else {
        return Json(json!({"ok": true})).into_response();
    };
    if let Err(e) = telegram_api(&token, "sendMessage", payload).await {
        eprintln!("Telegram webhook delivery failed: {e}");
    }
    Json(json!({"ok": true})).into_response()
}

async fn configure_telegram_webhook() {
    let token = std::env::var("TELEGRAM_BOT_TOKEN").unwrap_or_default();
    let secret = std::env::var("TELEGRAM_WEBHOOK_SECRET").unwrap_or_default();
    let public_url = std::env::var("TELEGRAM_PUBLIC_URL").unwrap_or_default();
    if token.is_empty() { return; }
    if secret.is_empty() || !public_url.starts_with("https://") {
        eprintln!("Telegram webhook not configured: set TELEGRAM_WEBHOOK_SECRET and HTTPS TELEGRAM_PUBLIC_URL");
        return;
    }
    let payload = json!({"url":format!("{}/telegram/webhook",public_url.trim_end_matches('/')),"secret_token":secret,"allowed_updates":["message"]});
    if let Err(e) = telegram_api(&token, "setWebhook", payload).await {
        eprintln!("Telegram setWebhook failed: {e}");
    }
}

async fn health_check(State(app): State<App>) -> Response {
    // Liveness/readiness endpoint: do not report healthy while PostgreSQL is unavailable.
    match sqlx::query_scalar::<_, i32>("SELECT 1").fetch_one(&app.db).await {
        Ok(_) => (StatusCode::OK, Json(json!({"ok": true, "database": "ready"}))).into_response(),
        Err(e) => {
            eprintln!("health database check failed: {e}");
            (StatusCode::SERVICE_UNAVAILABLE, Json(json!({"ok": false, "database": "unavailable"}))).into_response()
        }
    }
}

async fn headers(req: axum::extract::Request, next: Next) -> Response {
    let is_static = req.uri().path().starts_with("/static/");
    let mut r = next.run(req).await;
    let cache = if is_static && r.status().is_success() { "public, max-age=31536000, immutable" } else { "no-store" };
    for (k, v) in [(header::CACHE_CONTROL, cache), (header::X_FRAME_OPTIONS, "DENY"), (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        (header::REFERRER_POLICY, "same-origin"), (header::STRICT_TRANSPORT_SECURITY, "max-age=31536000"),
        (header::HeaderName::from_static("permissions-policy"), "camera=(), microphone=(), geolocation=()"),
        (header::HeaderName::from_static("cross-origin-resource-policy"), "same-origin"),
        (header::CONTENT_SECURITY_POLICY, "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")] {
        r.headers_mut().insert(k, HeaderValue::from_static(v));
    }
    r
}

#[cfg(test)]
mod safety_tests {
    use super::*;

    #[test]
    fn chat_censor_handles_repeated_words_and_unicode_without_panicking() {
        assert_eq!(censor_message("ХУЙ и хуй"), "**** и ****");
        assert_eq!(censor_message("fuck shit"), "**** ****");
        assert_eq!(censor_message("обычный текст"), "обычный текст");
    }

    #[test]
    fn admin_role_hierarchy_is_ordered_and_unknown_roles_are_users() {
        assert_eq!(role_rank("user"), 0);
        assert_eq!(role_rank("moderator"), 1);
        assert_eq!(role_rank("admin"), 2);
        assert_eq!(role_rank("owner"), 3);
        assert_eq!(role_rank("unexpected"), 0);
    }

    #[test]
    fn mines_multiplier_matches_expected_probability_and_rejects_invalid_state() {
        assert_eq!(mines_multiplier(5, 0), None);
        assert_eq!(mines_multiplier(0, 1), None);
        assert_eq!(mines_multiplier(24, 2), None);
        assert_eq!(mines_multiplier(5, 1), Some(1.2125));
        assert!(mines_multiplier(5, 20).is_some());
    }

    #[test]
    fn crash_multiplier_is_monotonic_and_bounded() {
        let start=1000.0;
        assert_eq!(crash_multiplier(start,start),1.0);
        assert!(crash_multiplier(start,start+1.0)>crash_multiplier(start,start+0.5));
        assert_eq!(crash_multiplier(start,start+10_000.0),99.99);
    }

    #[test]
    fn money_formats_signed_values_without_overflow() {
        assert_eq!(money(1_234_567), "1 234 567");
        assert_eq!(money(-1_234), "-1 234");
        assert_eq!(money(i64::MIN), "-9 223 372 036 854 775 808");
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let secret = std::env::var("APP_SECRET").or_else(|_| std::env::var("SECRET_KEY"))?;
    if secret.len() < 32 { return Err("APP_SECRET/SECRET_KEY должен быть не короче 32 символов".into()); }
    let db = PgPoolOptions::new().max_connections(5).connect(&std::env::var("DATABASE_URL")?).await?;
    sqlx::raw_sql(concat!("SELECT pg_advisory_xact_lock(7000);\n", include_str!("../schema.sql"))).execute(&db).await?;
    let mut tpl = Environment::new();
    // HTML-экранирование включено для всех шаблонов .html.
    // Единственный доверенный HTML-фрагмент — уже отрендеренный body в base.html.
    tpl.set_auto_escape_callback(|name| {
        if name.ends_with(".html") { AutoEscape::Html } else { AutoEscape::None }
    });
    tpl.set_loader(minijinja::path_loader("templates"));
    tpl.add_filter("money", money);
    tpl.add_function("asset", |n: String| {
        let v = std::fs::metadata(format!("static/{n}")).and_then(|m| m.modified()).ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok()).map_or(0, |d| d.as_secs());
        format!("/static/{n}?v={v}")
    });
    let app = App { db, key: Key::from(&Sha512::digest(secret.as_bytes())), tpl: Arc::new(tpl), hits: Default::default(), kdf: Arc::new(Semaphore::new(2)) };
    configure_telegram_webhook().await;
    let router = Router::new()
        .route("/", get(|| async { Redirect::to("/wheel") }))
        .route("/login", get(auth_page).post(login))
        .route("/register", get(auth_page).post(register))
        .route("/logout", post(logout))
        .route("/wheel", get(wheel))
        .route("/crash", get(crash_page))
        .route("/crash/state", get(crash_state))
        .route("/crash/wait/:round_id", get(crash_wait))
        .route("/crash/bet", post(crash_bet))
        .route("/crash/cashout", post(crash_cashout))
        .route("/mines", get(mines_page))
        .route("/mines/state", get(mines_state))
        .route("/mines/start", post(mines_start))
        .route("/mines/pick", post(mines_pick))
        .route("/mines/cashout", post(mines_cashout))
        .route("/coinflip", get(coinflip_page).post(coinflip))
        .route("/promo", post(redeem_promo))
        .route("/gift", post(gift_transfer))
        .route("/chat/gift", post(chat_gift))
        .route("/spin", post(spin))
        .route("/online-ping", get(online_ping))
        .route("/profile/:username", get(profile_api))
        .route("/profile-view/:user_id", get(profile_view))
        .route("/api/leaderboard", get(leaderboard_api))
        .route("/leaderboard", get(leaderboard_page))
        .route("/api/notifications", get(notifications_api))
        .route("/notifications", get(notifications_page))
        .route("/settings", get(settings_page).post(settings_post))
        .route("/admin", get(admin_get).post(admin_page))
        .route("/chat/messages", get(chat_messages_api))
        .route("/chat/send", post(chat_send_api))
        .route("/telegram/webhook", post(telegram_webhook))
        .route("/health", get(health_check))
        .nest_service("/static", tower_http::services::ServeDir::new("static"))
        .layer(axum::extract::DefaultBodyLimit::max(16 * 1024))
        .layer(middleware::from_fn(headers))
        .layer(tower_http::compression::CompressionLayer::new())
        .with_state(app);
    let port = std::env::var("PORT").unwrap_or_else(|_| "8000".into());
    axum::serve(tokio::net::TcpListener::bind(format!("0.0.0.0:{port}")).await?, router).await?;
    Ok(())
}
