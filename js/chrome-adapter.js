(function () {
    const chromeObj = window.chrome || {};
    const native = !!(chromeObj.runtime?.id && chromeObj.storage?.local?.get);
    let csrfToken = '';
    let session = 0;
    let callbackError = null;

    function normalizeOrigin(input) {
        if (typeof input !== 'string') return '';
        const value = input.trim();
        if (!/^https?:\/\/[^/\\]/i.test(value) || /[\s\\]/.test(value)) return '';
        try {
            const url = new URL(value);
            if (url.username || url.password || !url.hostname) return '';
            if (location.protocol === 'https:' && url.protocol !== 'https:') return '';
            return url.origin;
        } catch (_) {
            return '';
        }
    }

    function rememberOrigin(origin) {
        if (origin) {
            localStorage.setItem('WebNav_customDomain', origin);
            localStorage.setItem('WebNav_confirmedOrigin', origin);
        } else {
            localStorage.removeItem('WebNav_customDomain');
            localStorage.removeItem('WebNav_confirmedOrigin');
        }
    }

    function loadOrigin() {
        const origin = normalizeOrigin(localStorage.getItem('WebNav_customDomain'));
        if (origin && origin !== location.origin && localStorage.getItem('WebNav_confirmedOrigin') !== origin) {
            const trusted = confirm(`旧版配置将使用 ${origin} 登录并读写书签。确认信任该服务吗？`);
            rememberOrigin(trusted ? origin : '');
            if (!trusted) return '';
        }
        return origin;
    }

    const base = loadOrigin();

    function getCsrfToken() {
        if (!base || base === location.origin) {
            const cookie = document.cookie.match(/(?:^|;\s*)webnav_csrf=([^;]+)/);
            if (cookie) return decodeURIComponent(cookie[1]);
        }
        return csrfToken;
    }

    function responseError(status, result) {
        const message = typeof result?.error === 'string' ? result.error : `HTTP ${status}`;
        return Object.assign(new Error(message), { status, code: result?.code });
    }

    async function request(path, options = {}, token = getCsrfToken()) {
        const generation = session;
        if (native && !base) throw new Error('本地扩展未配置远程服务');
        const headers = new Headers(options.headers);
        if (/^(POST|PUT|DELETE)$/i.test(options.method)) {
            if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
            headers.set('X-CSRF-Token', token);
        }
        const response = await fetch(base + path, {
            ...options,
            headers,
            credentials: base && base !== location.origin ? 'include' : 'same-origin'
        });
        if (path === '/api/auth/logout') return response;
        if (generation !== session) throw new Error('会话已切换');
        if (response.status === 401 && !['/api/auth/login', '/api/auth/me', '/api/setup/init'].includes(path)) {
            window.dispatchEvent(new CustomEvent('webnav:unauthorized'));
        }
        if (response.status === 409) {
            const error = responseError(response.status, await response.json().catch(() => null));
            if (error.code === 'ACCOUNT_MISMATCH' && generation === session) {
                window.dispatchEvent(new CustomEvent('webnav:unauthorized', { detail: error }));
            }
            throw error;
        }
        return response;
    }

    async function postJson(path, payload, { keepalive = false, expectedUserId = window.webnavApi.userId } = {}) {
        const body = JSON.stringify({ ...payload, expectedUserId });
        if (keepalive && new Blob([body]).size > 60 * 1024) {
            throw new Error('数据超过后台发送上限，请返回页面重试');
        }
        const response = await request(path, {
            method: 'POST',
            keepalive,
            body
        });
        const result = await response.json().catch(() => null);
        if (!response.ok || result?.ok !== true) throw responseError(response.status, result);
        if (!Number.isInteger(result.version)) {
            throw new Error('服务器未返回有效的存储版本');
        }
        return result;
    }

    function normalizeKeys(keys) {
        if (keys == null) return null;
        if (Array.isArray(keys)) return keys.map(String);
        if (typeof keys === 'string') return [keys];
        if (typeof keys === 'object') return Object.keys(keys);
        return null;
    }

    function complete(callback, error, ...args) {
        if (typeof callback !== 'function') return;
        const previous = callbackError;
        callbackError = error;
        try {
            callback(...args);
        } finally {
            callbackError = previous;
        }
    }

    function storageArea(area) {
        return {
            get(keys, callback) {
                return postJson('/api/storage/get', { area, keys: normalizeKeys(keys) })
                    .then(result => {
                        const items = result.items;
                        if (!items || typeof items !== 'object' || Array.isArray(items)) {
                            throw new Error('存储响应无效');
                        }
                        const output = keys && typeof keys === 'object' && !Array.isArray(keys)
                            ? { ...keys, ...items } : items;
                        return [output, result.version];
                    })
                    .then(args => complete(callback, null, ...args),
                        error => complete(callback, error));
            },
            set(items, callback, { expectedVersion, ...options } = {}) {
                return postJson('/api/storage/set', { area, items, expectedVersion }, options)
                    .then(result => complete(callback, null, result.version),
                        error => complete(callback, error));
            },
            remove(keys, callback) {
                return postJson('/api/storage/remove', { area, keys: normalizeKeys(keys) || [] })
                    .then(result => complete(callback, null, result.version),
                        error => complete(callback, error));
            }
        };
    }

    const remoteStorage = { local: storageArea('local'), sync: storageArea('sync') };
    if (!native) {
        const runtime = chromeObj.runtime || {};
        Object.defineProperty(runtime, 'lastError', {
            get: () => callbackError,
            configurable: true
        });
        chromeObj.runtime = runtime;
        chromeObj.storage = remoteStorage;
        window.chrome = chromeObj;
    }

    window.webnavApi = {
        normalizeOrigin,
        rememberOrigin,
        getBaseUrl: () => base,
        getCsrfToken,
        setCsrfToken(token) {
            if (typeof token === 'string') csrfToken = token;
        },
        reset() {
            session++;
            csrfToken = '';
        },
        request,
        isLocalExtension: () => native && !base,
        get storage() {
            return native && !base ? chromeObj.storage.local : remoteStorage.local;
        },
        get lastError() {
            return native && !base ? chromeObj.runtime.lastError : callbackError;
        }
    };
})();
