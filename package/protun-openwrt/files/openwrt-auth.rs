// SPDX-License-Identifier: GPL-3.0-or-later
// Production Muon APIs; no test_utils feature or development login helper.
use super::{
    STOP,
    cache::{DiskCache, Selector, SelectorCookie},
    config::Config,
    failure, protect,
};
use async_compat::Compat;
use muon::{
    App, Environment,
    auth::{ForkFlowResult, LoginFlow},
    cookie_store::{CookieStore, CookieStoreSetResult},
    rt::{
        Monotonic, MuonSystemTime, OperatingSystem, Resolve, SinceUnixEpoch, SystemTimeFactory,
        TcpConnect,
    },
};
use url::Url;
use std::{
    ffi::CString,
    future::Future,
    io::{self, Write},
    os::fd::AsRawFd,
    pin::Pin,
    sync::{Arc, Mutex, atomic::Ordering},
    time::{Duration, Instant},
};

pub(super) const VPN_APP_VERSION: &str = "linux-vpn-gui@5.8.7+aarch64";
pub(super) const VPN_USER_AGENT: &str = "ProtonVPN/5.8.7 (Linux; ubuntu/24.04)";

pub(super) fn vpn_app() -> io::Result<App> {
    configured_app(VPN_APP_VERSION, None, "user_agent")
}

pub(super) fn configured_app(
    configured: &str,
    user_agent: Option<&str>,
    ua_field: &str,
) -> io::Result<App> {
    let version = match configured.split_once('@') {
        Some(("linux-vpn-openwrt", _)) => VPN_APP_VERSION,
        _ => configured,
    };
    let app = App::new(version).map_err(|_| failure("Invalid Proton app version"))?;
    let version_number = app.app_version().version().ok_or_else(|| {
        failure("Use a qualified Proton app version such as platform-product@version")
    })?;
    let user_agent = user_agent
        .or((version == VPN_APP_VERSION).then_some(VPN_USER_AGENT))
        .ok_or_else(|| failure(&format!("Set local_agent.{ua_field} for a custom app version")))?;
    if user_agent.is_empty()
        || user_agent.trim() != user_agent
        || !user_agent.bytes().all(|b| b == b' ' || b.is_ascii_graphic())
    {
        return Err(failure(&format!("Invalid local_agent.{ua_field}")));
    }
    if let Some(reported) = user_agent.strip_prefix("ProtonVPN/") {
        let version_number = version_number.to_string();
        let core = version_number.split('+').next().unwrap_or_default();
        if reported.split_ascii_whitespace().next() != Some(core) {
            return Err(failure(&format!(
                "local_agent.{ua_field} ProtonVPN version must match the app version"
            )));
        }
    }
    Ok(app.with_user_agent(user_agent))
}

#[derive(Clone, Debug)]
pub(super) struct Clock(Instant);
impl Default for Clock {
    fn default() -> Self {
        Self(Instant::now())
    }
}
impl muon::rt::Sleep for Clock {
    type Sleep<'a>
        = Pin<Box<dyn Future<Output = ()> + Send + Sync + 'a>>
    where
        Self: 'a;
    fn sleep(&self, duration: Duration) -> Self::Sleep<'static> {
        Box::pin(tokio::time::sleep(duration))
    }
}
impl muon::rt::InstantFactory for Clock {
    type Instant = muon::rt::MuonInstant;
    fn now(&self) -> Self::Instant {
        muon::rt::MuonInstant::from_duration(self.0.elapsed())
    }
}
// Instant never goes backwards and shares its epoch across clones.
unsafe impl Monotonic for Clock {}
impl SystemTimeFactory for Clock {
    type SystemTime = MuonSystemTime;
    fn now(&self) -> Self::SystemTime {
        MuonSystemTime::since_unix_epoch(
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default(),
        )
    }
}
#[derive(Clone, Debug)]
struct Dialer {
    device: CString,
    mark: Option<u32>,
}
impl TcpConnect for Dialer {
    type Socket = Compat<tokio::net::TcpStream>;
    type Err = io::Error;
    async fn tcp_connect(&self, addr: std::net::SocketAddr) -> io::Result<Self::Socket> {
        let socket = if addr.is_ipv4() {
            tokio::net::TcpSocket::new_v4()?
        } else {
            tokio::net::TcpSocket::new_v6()?
        };
        if !protect(socket.as_raw_fd(), &self.device, self.mark) {
            return Err(failure("Cannot protect authentication socket"));
        }
        let stream = tokio::time::timeout(Duration::from_secs(30), socket.connect(addr))
            .await
            .map_err(|_| failure("Authentication transport timed out"))??;
        Ok(Compat::new(stream))
    }
}
#[derive(Clone, Debug, Default)]
struct Resolver;
impl Resolve for Resolver {
    type Err = io::Error;
    async fn resolve(&self, host: &str) -> io::Result<Vec<std::net::IpAddr>> {
        Ok(tokio::net::lookup_host((host, 443))
            .await?
            .map(|a| a.ip())
            .collect())
    }
}
#[derive(Clone, Debug)]
struct Os {
    clock: Clock,
    dialer: Dialer,
    resolver: Resolver,
}
impl OperatingSystem for Os {
    type Resolver = Resolver;
    type TcpConnector = Dialer;
    type Time = Clock;
    fn get_time_capabilities(&self) -> &Clock {
        &self.clock
    }
    fn get_tcp_connector(&self) -> &Dialer {
        &self.dialer
    }
    fn get_resolver(&self) -> &Resolver {
        &self.resolver
    }
}
#[derive(Clone, Debug)]
pub(super) struct Executor;
impl muon::rt::Spawn for Executor {
    fn spawn_obj(
        &self,
        future: muon::rt::FutureObj<'static, ()>,
    ) -> Result<(), muon::rt::SpawnError> {
        tokio::spawn(future);
        Ok(())
    }
}

#[derive(Clone, Default)]
struct Jar(Arc<Mutex<cookie_store::CookieStore>>);
impl std::fmt::Debug for Jar {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("PrivateCookieJar")
    }
}
impl CookieStore for Jar {
    fn set(&mut self, cookie: cookie_store::Cookie, url: &Url) -> CookieStoreSetResult {
        let _ = self.0.lock().unwrap().insert(cookie.into_owned(), url);
        CookieStoreSetResult::Pass
    }
    fn get(&self, url: &Url) -> Vec<cookie_store::RawCookie<'_>> {
        self.0
            .lock()
            .unwrap()
            .get_request_values(url)
            .map(|(name, value)| cookie_store::RawCookie::new(name.to_owned(), value.to_owned()))
            .collect()
    }
}

struct Terminal {
    file: std::fs::File,
    original: libc::termios,
}
impl Drop for Terminal {
    fn drop(&mut self) {
        unsafe { libc::tcsetattr(self.file.as_raw_fd(), libc::TCSANOW, &self.original) };
    }
}
pub(super) fn prompt(label: &str, secret: bool) -> io::Result<String> {
    let file = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open("/dev/tty")?;
    let mut original: libc::termios = unsafe { std::mem::zeroed() };
    if unsafe { libc::tcgetattr(file.as_raw_fd(), &mut original) } < 0 {
        return Err(io::Error::last_os_error());
    }
    let mut terminal = Terminal { file, original };
    terminal.file.write_all(label.as_bytes())?;
    terminal.file.flush()?;
    if secret {
        let mut hidden = original;
        hidden.c_lflag &= !(libc::ECHO | libc::ECHONL);
        if unsafe { libc::tcsetattr(terminal.file.as_raw_fd(), libc::TCSAFLUSH, &hidden) } < 0 {
            return Err(io::Error::last_os_error());
        }
    }
    let mut bytes = Vec::new();
    loop {
        let mut byte = 0u8;
        let n = unsafe { libc::read(terminal.file.as_raw_fd(), (&mut byte as *mut u8).cast(), 1) };
        if n < 0 {
            return Err(io::Error::last_os_error());
        }
        if n == 0 || STOP.load(Ordering::Relaxed) {
            return Err(failure("Login interrupted"));
        }
        if byte == b'\n' {
            break;
        }
        if bytes.len() >= 4096 {
            return Err(failure("Login input is too long"));
        }
        bytes.push(byte);
    }
    if secret {
        terminal.file.write_all(b"\n")?;
    }
    String::from_utf8(bytes).map_err(|_| failure("Login input must be UTF-8"))
}
pub(super) async fn prompt_secret_async(label: &'static str) -> io::Result<String> {
    // Keep Muon's connection driver running while the terminal waits for input.
    tokio::task::spawn_blocking(move || prompt(label, true))
        .await
        .map_err(|_| failure("Secret terminal input could not finish"))?
}
pub(super) fn erase(value: &mut String) {
    // Overwriting with zero bytes preserves UTF-8 validity. The SDK may have its
    // own copies; this only erases the command's owned prompt buffer.
    unsafe { value.as_mut_vec().fill(0) };
}

pub fn login(config: &Config, cache: &DiskCache) -> io::Result<()> {
    if unsafe { libc::geteuid() } != 0 {
        return Err(failure("Run account login as root"));
    }
    let agent = config
        .local_agent
        .as_ref()
        .ok_or_else(|| failure("Configure local_agent before login"))?;
    let app = agent.login_app()?;
    let child = agent.app()?;
    let fork_target = child.app_version().name()
        .ok_or_else(|| failure("Missing VPN app name"))?
        .to_string();
    let username = prompt("Proton username: ", false)?;
    let mut password = prompt("Proton password: ", true)?;
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let result=runtime.block_on(async {
        let jar=Jar::default();
        let session=muon::Client::builder(app,Environment::new_prod())
            .with_operating_system(Os { clock:Clock::default(), dialer:Dialer {
                device:CString::new(config.uplink_device.as_str()).map_err(|_|failure("Invalid uplink"))?,
                mark:config.socket_mark }, resolver:Resolver },rand::rng())
            .with_multi_thread_executor(Executor).without_persistence::<()>()
            .with_cookie_store(jar.clone()).build().map_err(|_|failure("Cannot initialize Proton authentication"))?
            .new_session_without_credentials(()).await.map_err(|_|failure("Cannot initialize Proton session"))?;
        let flow=tokio::time::timeout(Duration::from_secs(120),session.auth().login(username.trim(),&password)).await;
        erase(&mut password);
        let session=match flow.map_err(|_|failure("Proton login timed out"))? {
            LoginFlow::Ok(session,_)=>session,
            LoginFlow::TwoFactor(flow,_)=>{
                if !flow.has_totp(){return Err(failure("This account requires a hardware security key; use --import-session from an authenticated client"))}
                let mut code=prompt_secret_async("Proton authenticator code: ").await?;
                let result=tokio::time::timeout(Duration::from_secs(60),flow.totp(&code)).await;
                erase(&mut code);
                result.map_err(|_|failure("Two-factor login timed out"))?
                    .map_err(|_|failure("Two-factor login failed"))?
            },
            LoginFlow::Failed {..}=>return Err(failure("Proton login failed; verify credentials, app version and account verification requirements")),
        };
        let fork = tokio::time::timeout(Duration::from_secs(60), session.fork(fork_target).send())
            .await.map_err(|_| failure("Session fork timed out"))?;
        let selector = match fork {
            ForkFlowResult::Success(_, selector) => selector,
            ForkFlowResult::Failure { .. } => return Err(failure("Proton session fork failed")),
        };
        // Only forward unexpired cookies scoped to the VPN API. Do not copy
        // cookies belonging to a different parent application's host.
        let vpn_api=Url::parse("https://vpn-api.proton.me/").map_err(|_|failure("Invalid VPN API URL"))?;
        let cookies=jar.0.lock().unwrap().get_request_values(&vpn_api)
            .map(|(name,value)|SelectorCookie{name:name.to_owned(),value:value.to_owned()}).collect();
        cache.save_selector(&Selector{selector,cookies})
    });
    erase(&mut password);
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn packaged_legacy_identity_uses_the_vpn_profile_for_login_and_fork() {
        for configured in [VPN_APP_VERSION, "linux-vpn-openwrt@3.0.5", "linux-vpn-openwrt@1.0.0"] {
            let app = configured_app(configured, None, "user_agent").unwrap();
            assert_eq!(app.app_version().to_string(), VPN_APP_VERSION);
            assert_eq!(app.app_version().name().unwrap().to_string(), "linux-vpn-gui");
            assert_eq!(app.user_agent().as_ref(), VPN_USER_AGENT);
        }
    }

    #[test]
    fn custom_identity_requires_a_matching_user_agent() {
        let version = "linux-vpn-gui@5.8.8+aarch64";
        for ua in [None, Some(""), Some("fixture\nvalue"), Some(VPN_USER_AGENT)] {
            assert!(configured_app(version, ua, "login_user_agent")
                .unwrap_err().to_string().contains("login_user_agent"));
        }
        let user_agent = "ProtonVPN/5.8.8 (Linux; fixture/1)";
        let app = configured_app(version, Some(user_agent), "user_agent").unwrap();
        assert_eq!(app.to_string(), format!("{version} ({user_agent})"));
    }

    #[test]
    fn cookies_are_scoped_and_updates_replace_old_values() {
        let vpn = Url::parse("https://vpn-api.proton.me/").unwrap();
        let other = Url::parse("https://account.proton.me/").unwrap();
        let mut jar = Jar::default();
        for value in ["first", "second"] {
            let cookie =
                cookie_store::Cookie::parse(format!("test_cookie={value}; Path=/; Secure"), &vpn)
                    .unwrap();
            jar.set(cookie, &vpn);
        }
        let cookies = jar.get(&vpn);
        assert_eq!(cookies.len(), 1);
        assert_eq!(cookies[0].value(), "second");
        assert!(jar.get(&other).is_empty());
    }
}
