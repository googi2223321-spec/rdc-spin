use rand::{distributions::Alphanumeric, Rng};
use scrypt::{scrypt, Params};

pub fn token(n: usize) -> String {
    rand::thread_rng().sample_iter(&Alphanumeric).take(n).map(char::from).collect()
}

fn derive(pw: &str, salt: &str, n: u32, r: u32, p: u32) -> Option<String> {
    if !n.is_power_of_two() { return None; }
    let params = Params::new(n.trailing_zeros() as u8, r, p, 64).ok()?;
    let mut out = [0u8; 64];
    scrypt(pw.as_bytes(), salt.as_bytes(), &params, &mut out).ok()?;
    Some(hex::encode(out))
}

/// Формат Werkzeug: scrypt:N:r:p$salt$hex, старые пароли продолжают работать.
pub fn hash(pw: &str) -> String {
    let salt = token(16);
    let h = derive(pw, &salt, 32768, 8, 1).expect("scrypt");
    format!("scrypt:32768:8:1${salt}${h}")
}

pub fn verify(pw: &str, stored: &str) -> bool {
    let mut it = stored.split('$');
    let (Some(method), Some(salt), Some(expected)) = (it.next(), it.next(), it.next()) else { return false };
    let m: Vec<&str> = method.split(':').collect();
    if m.len() != 4 || m[0] != "scrypt" { return false; }
    let (Ok(n), Ok(r), Ok(p)) = (m[1].parse(), m[2].parse(), m[3].parse()) else { return false };
    // Сравнение без раннего выхода, чтобы не давать подсказок по времени.
    derive(pw, salt, n, r, p).is_some_and(|h| h.len() == expected.len()
        && h.bytes().zip(expected.bytes()).fold(0, |d, (a, b)| d | (a ^ b)) == 0)
}
