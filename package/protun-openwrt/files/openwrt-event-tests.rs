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
