mod auth;
use axum::{extract::{Form, State}, http::{header, HeaderValue, StatusCode, Uri}, middleware::{self, Next},
    response::{Html, IntoResponse, Redirect, Response}, routing::{get, post}, Json, Router};
use axum_extra::extract::cookie::{Cookie, Key, PrivateCookieJar, SameSite};
use minijinja::{context, AutoEscape, Environment, Value};
use rand::distributions::{Distribution, WeightedIndex};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha512};
use sqlx::{postgres::PgPoolOptions, PgPool, Row};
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
    #[serde(default)] password: String, #[serde(default)] stake: String, #[serde(default)] seq: String }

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
    let common = context! { csrf => s.csrf, user => u, request => context!{ path => path } };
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

fn money(v: i64) -> String {
    let d = v.unsigned_abs().to_string();
    let mut out = String::from(if v < 0 { "-" } else { "" });
    for (i, c) in d.chars().enumerate() {
        if i > 0 && (d.len() - i) % 3 == 0 { out.push(' '); }
        out.push(c);
    }
    out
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

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let secret = std::env::var("SECRET_KEY")?;
    if secret.len() < 32 { return Err("SECRET_KEY должен быть не короче 32 символов".into()); }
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
    let router = Router::new()
        .route("/", get(|| async { Redirect::to("/wheel") }))
        .route("/login", get(auth_page).post(login))
        .route("/register", get(auth_page).post(register))
        .route("/logout", post(logout))
        .route("/wheel", get(wheel))
        .route("/spin", post(spin))
        .route("/online-ping", get(online_ping))
        .route("/health", get(|| async { "ok" }))
        .nest_service("/static", tower_http::services::ServeDir::new("static"))
        .layer(axum::extract::DefaultBodyLimit::max(16 * 1024))
        .layer(middleware::from_fn(headers))
        .layer(tower_http::compression::CompressionLayer::new())
        .with_state(app);
    let port = std::env::var("PORT").unwrap_or_else(|_| "8000".into());
    axum::serve(tokio::net::TcpListener::bind(format!("0.0.0.0:{port}")).await?, router).await?;
    Ok(())
}
