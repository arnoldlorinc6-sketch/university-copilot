"""Small isolated-world probes. Never return DOM text, URLs or session values."""
import json


MOODLE_ORIGIN = 'https://itc.semmelweis.hu'
MOODLE_PATH = '/moodle/'
IDP_ORIGIN = 'https://seka.semmelweis.hu'
IDP_PATH = '/simplesaml/module.php/core/loginuserpass.php'
IDP_PATHS = (IDP_PATH, '/simplesaml/module.php/core/loginuserpass')
ACS_PATH = '/Shibboleth.sso/SAML2/POST'


def _helpers():
    return r"""
    const moodleOrigin = MOODLE_ORIGIN, idpOrigin = IDP_ORIGIN;
    const idpPath = IDP_PATH, moodlePath = MOODLE_PATH, acsPath = ACS_PATH;
    const here = new URL(location.href);
    const allowedIdpPath = path => [idpPath, idpPath.replace(/\.php$/, '')].includes(path);
    const idp = here.origin === idpOrigin && allowedIdpPath(here.pathname) && !here.username && !here.password;
    const moodle = here.origin === moodleOrigin && here.pathname.startsWith(moodlePath) && !here.username && !here.password;
    const visible = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
    const challenge = () => !!document.querySelector(
        '[id*="captcha" i], [class*="captcha" i], [data-sitekey], iframe[src*="captcha" i], ' +
        '[id*="cf-chl" i], input[autocomplete="one-time-code"], input[name*="otp" i], ' +
        'input[name*="mfa" i], input[name*="verification" i], input[name*="securitycode" i]');
    const authenticated = () => moodle && !challenge() &&
        !document.querySelector('input[name="password"], input[name="SAMLResponse"]') &&
        Array.from(document.querySelectorAll('a[href]')).some(a => {
            try { const u = new URL(a.href); return u.origin === moodleOrigin && u.pathname === moodlePath + 'login/logout.php'; }
            catch (_) { return false; }
        });
    const loginForm = () => {
        if (!idp || challenge()) return null;
        const users = document.querySelectorAll('input[name="username"]');
        const passwords = document.querySelectorAll('input[name="password"]');
        const states = document.querySelectorAll('input[name="AuthState"]');
        if (users.length !== 1 || passwords.length !== 1 || states.length > 1) return null;
        const user = users[0], password = passwords[0], state = states[0], form = user.form;
        if (!form || password.form !== form || form.method.toLowerCase() !== 'post' ||
            !['text', 'email'].includes(user.type) || password.type !== 'password' ||
            (state && (state.form !== form || state.type !== 'hidden' || !state.value)) ||
            !visible(user) || !visible(password) || user.disabled || password.disabled ||
            user.readOnly || password.readOnly || form.target && form.target !== '_self') return null;
        let action;
        try { action = new URL(form.action); } catch (_) { return null; }
        if (action.origin !== idpOrigin || !allowedIdpPath(action.pathname) || action.username || action.password) return null;
        const queryStates = action.searchParams.getAll('AuthState');
        if (queryStates.length > 1 || (queryStates.length && !queryStates[0]) ||
            (!state && queryStates.length !== 1) ||
            (state && queryStates.length && state.value !== queryStates[0])) return null;
        for (const input of form.querySelectorAll('input, select, textarea')) {
            if (input === user || input === password || input === state || input.disabled) continue;
            // SeKA's normal Login control is an image submit input.
            if (!['hidden', 'submit', 'button', 'image'].includes(input.type)) return null;
        }
        return {form, user, password};
    };
    """.replace('MOODLE_ORIGIN', json.dumps(MOODLE_ORIGIN)).replace('IDP_ORIGIN', json.dumps(IDP_ORIGIN)).replace(
        'IDP_PATH', json.dumps(IDP_PATH)).replace('MOODLE_PATH', json.dumps(MOODLE_PATH)).replace('ACS_PATH', json.dumps(ACS_PATH))


def probe_script(permit):
    return '(() => {' + _helpers() + r"""
        if (document.readyState !== 'complete') return 'loading';
        if (authenticated()) return 'authenticated';
        if (challenge()) return 'manual_required';
        if (idp) {
            const fields = loginForm();
            if (fields) {
                globalThis.__moodleLoginPermit = {id: PERMIT, fields};
                return 'form';
            }
            // The website, never this coordinator, submits its own SAML relay.
            const relay = document.querySelector('input[type="hidden"][name="SAMLResponse"]');
            if (relay && relay.form) {
                const action = new URL(relay.form.action);
                if (action.origin === moodleOrigin && action.pathname === acsPath && relay.form.method === 'post') return 'redirecting';
            }
            return 'manual_required';
        }
        if (moodle) return 'guest';
        if (here.origin === moodleOrigin && here.pathname === acsPath) return 'redirecting';
        return 'manual_required';
    })()""".replace('PERMIT', json.dumps(permit))


def submit_script(permit, credentials):
    # Called only AFTER the credential-free probe has recognized the exact form.
    return '(() => {' + _helpers() + r"""
        const armed = globalThis.__moodleLoginPermit;
        delete globalThis.__moodleLoginPermit;
        const fields = loginForm();
        if (!armed || armed.id !== PERMIT || !fields || fields.form !== armed.fields.form ||
            fields.user !== armed.fields.user || fields.password !== armed.fields.password) return 'manual_required';
        const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        const pair = CREDENTIALS;
        set.call(fields.user, pair[0]);
        set.call(fields.password, pair[1]);
        if (fields.user.value !== pair[0] || fields.password.value !== pair[1]) {
            set.call(fields.user, ''); set.call(fields.password, '');
            return 'manual_required';
        }
        for (const input of [fields.user, fields.password]) {
            input.dispatchEvent(new Event('input', {bubbles:true}));
            input.dispatchEvent(new Event('change', {bubbles:true}));
        }
        const checked = loginForm();
        if (!checked || checked.form !== fields.form || checked.user !== fields.user || checked.password !== fields.password) {
            set.call(fields.user, ''); set.call(fields.password, '');
            return 'manual_required';
        }
        HTMLFormElement.prototype.requestSubmit.call(fields.form);
        return 'submitted';
    })()""".replace('PERMIT', json.dumps(permit)).replace('CREDENTIALS', json.dumps(list(credentials)))


CLEAR_PERMIT = 'delete globalThis.__moodleLoginPermit;'
