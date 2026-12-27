// SPDX-License-Identifier: GPL-3.0-or-later
use super::*;
use protun_next::api::events::ApiEndpoint;

#[test]
fn selector_consumption_is_independent_of_callback_timing() {
    for poll_between in [true, false] {
        let events = AgentEvents::default();
        events.receive(Event::LocalAgentError {
            error: ErrorEvent::ApiError {
                endpoint: ApiEndpoint::Auth,
                http_code: Some(422),
                proton_code: Some(10013),
                message: None,
                refresh_token_invalid: true,
            },
        });
        if poll_between {
            assert!(!events.need_login.swap(false, Ordering::Relaxed));
        }
        events.receive(Event::LocalAgentError {
            error: ErrorEvent::ForkSelectorNeeded,
        });
        assert!(events.need_login.swap(false, Ordering::Relaxed));
        assert!(!events.need_login.swap(false, Ordering::Relaxed));
        assert!(events.api_failed.swap(false, Ordering::Relaxed));
        assert!(!events.fatal.load(Ordering::Relaxed));
    }
}

#[test]
fn reconnect_budget_starts_once_per_outage() {
    let now = Instant::now();
    let budget = Duration::from_secs(60);
    let initial = connection_deadline(None, false, now, budget);
    assert_eq!(initial, Some(now + budget));
    let connected = connection_deadline(initial, true, now, budget);
    assert_eq!(connected, None);
    let later = now + Duration::from_secs(300);
    let retry = connection_deadline(connected, false, later, budget);
    assert_eq!(retry, Some(later + budget));
    assert_eq!(connection_deadline(retry, false, later + budget, budget), retry);
}
