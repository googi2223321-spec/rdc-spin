use rand::{distributions::Alphanumeric, Rng};
use scrypt::{scrypt, Params};

pub fn token(n: usize) -> String {
    rand::thread_rng().sample_iter(&Alphanumeric).take(n).map(char::from).collect()
}

fn derive(pw: &str, salt: &str, n: u32, r: u32, p: u32) -> Option<String> {
    // Stored hashes are database input: never let corrupt/tampered parameters
    // request unbounded CPU or memory from the login endpoint.
    if n != 32_768 || r != 8 || p != 1 || salt.len() != 16 {
        return None;
    }
    let params = Params::new(15, 8, 1, 64).ok()?;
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
    if m.len() != 4 || m[0] != "scrypt" || m[1] != "32768" || m[2] != "8" || m[3] != "1"
        || expected.len() != 128 || !expected.bytes().all(|b| b.is_ascii_hexdigit()) {
        return false;
    }
    // Сравнение без раннего выхода, чтобы не давать подсказок по времени.
    derive(pw, salt, 32_768, 8, 1).is_some_and(|h|
        h.bytes().zip(expected.bytes()).fold(0u8, |d, (a, b)| d | (a ^ b)) == 0)
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generated_hash_verifies_only_correct_password() {
        let hash = hash("correct horse battery staple");
        assert!(verify("correct horse battery staple", &hash));
        assert!(!verify("incorrect password", &hash));
    }

    #[test]
    fn malformed_hashes_are_rejected() {
        let malformed = vec![
            String::new(),
            "scrypt".to_owned(),
            "scrypt:32768:8:1$salt$xyz".to_owned(),
            "pbkdf2$salt$hash".to_owned(),
            format!("scrypt:1048576:8:1$abcdefghijklmnop${}", "0".repeat(128)),
            format!("scrypt:32768:8:1$abcdefghijklmnop${}", "z".repeat(128)),
        ];
        for value in malformed {
            assert!(!verify("password", &value));
        }
    }

    #[test]
    fn tokens_have_requested_length_and_alphanumeric_content() {
        let value = token(64);
        assert_eq!(value.len(), 64);
        assert!(value.bytes().all(|c| c.is_ascii_alphanumeric()));
    }
}
