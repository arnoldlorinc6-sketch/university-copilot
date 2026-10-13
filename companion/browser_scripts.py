"""DOM-only login adapter. No HTTP, browser storage, or credential-bearing results.

Selectors were inspected on the public login page and its login component bundle.
All probes return only a fixed state name. Secrets appear only in an ephemeral
invocation of the field-fill function, never in a stored script or callback.
"""
import json


_HELPERS = r"""
const visible = e => !!e && e.getClientRects().length > 0 &&
    getComputedStyle(e).visibility !== 'hidden';
const one = selector => {
    const found = [...document.querySelectorAll(selector)].filter(visible);
    return found.length === 1 ? found[0] : null;
};
const trusted = location.origin === 'https://neptunweb.semmelweis.hu';
const loginRoute = location.pathname.replace(/\/$/, '') === '/hallgato/login';
const captcha = [...document.querySelectorAll(
    'neptun-captcha-dialog-content, neptun-form-captcha, [id*="captcha" i], ' +
    '[class*="captcha" i], iframe[src*="captcha" i], iframe[src*="challenges.cloudflare" i], ' +
    '[id^="cf-chl"], iframe[title*="challenge" i]'
)].some(visible);
// Angular's dialog host uses display: contents: only its descendants have
// layout rectangles. Require one rendered dialog, not a box on the host.
const dialogs = [...document.querySelectorAll('neptun-two-factor-dialog-content')]
    .filter(e => visible(e) || [...e.querySelectorAll('input, button')].some(visible));
const twoFactor = dialogs.length === 1 ? dialogs[0] : null;
const codeInput = twoFactor && one(
    'neptun-two-factor-dialog-content input[id="two-factor-qr-code-input-form-input"], ' +
    'neptun-two-factor-dialog-content input[id="two-factor-qr-code-input"], ' +
    'neptun-two-factor-dialog-content [id="two-factor-qr-code-input"] input'
);
const codeButton = twoFactor && one('neptun-two-factor-dialog-content button[id="login-button"]');
const username = one('app-login input#userName');
const password = one('app-login input#password-form-password');
const loginButton = one('app-login button#login-button');
const error = [...document.querySelectorAll(
    'mat-error, .invalid-feedback, neptun-request-error-indicator, ' +
    'neptun-push-notification-item.error, neptun-error-page, neptun-access-denied'
)].some(visible);
const header = [...document.querySelectorAll('neptun-header, header, [role="banner"]')].some(visible);
const accountMenu = [...document.querySelectorAll('neptun-user-menu-button')].some(visible);
const logout = [...document.querySelectorAll('button, a, [role="button"]')].some(e =>
    visible(e) && (/^(kijelentkezés|logout|log out|sign out)$/i.test(e.textContent.trim()) ||
    /^(kijelentkezés|logout|log out|sign out)$/i.test(e.getAttribute('aria-label') || '')));
const state = () => {
    if (!trusted) return 'untrusted';
    if (document.readyState !== 'complete') return 'loading';
    // Authenticated UI is stronger evidence than a route or an unrelated toast.
    if (header && (accountMenu || logout)) return 'authenticated';
    if (captcha) return 'captcha';
    if (error) return 'error';
    if (!loginRoute) return 'changed';
    if (twoFactor) return codeInput && !codeInput.disabled && !codeInput.readOnly && codeButton ? 'two_factor' : 'changed';
    if (username && password && loginButton) return 'credentials';
    return 'changed';
};
"""

PROBE = "(() => {" + _HELPERS + "return state();})()"


def fill_script(stage, values):
    """Return an ephemeral script that fills only the expected login stage."""
    if stage not in ("credentials", "two_factor"):
        raise ValueError("Unsupported login stage")
    action = r"""
const set = (e, value) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, value);
    e.dispatchEvent(new Event('input', {bubbles: true}));
    e.dispatchEvent(new Event('change', {bubbles: true}));
};
"""
    if stage == "credentials":
        action += "set(username, values[0]); set(password, values[1]);"
    else:
        action += "set(codeInput, values[0]);"
    return ("((values) => {" + _HELPERS +
            f"if (state() !== '{stage}') return state();" + action +
            "values.fill(null); return 'filled';})(" + json.dumps(values, ensure_ascii=True) + ")")


def submit_script(stage):
    if stage not in ("credentials", "two_factor"):
        raise ValueError("Unsupported login stage")
    target = "loginButton" if stage == "credentials" else "codeButton"
    return ("(() => {" + _HELPERS + f"if (state() !== '{stage}') return state();" +
            f"if ({target}.disabled) return 'disabled';" +
            f"{target}.click(); return 'submitted';" + "})()")
