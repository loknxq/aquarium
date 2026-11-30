// Shared client for the session-protected API. Tokens never leave this origin.
(() => {
    let csrfPromise;

    async function csrfToken() {
        if (!csrfPromise) {
            csrfPromise = fetch('/api/csrf', {
                credentials: 'same-origin',
                cache: 'no-store'
            }).then(async response => {
                if (!response.ok) throw new Error('Не удалось подготовить защищённый запрос');
                const data = await response.json();
                if (!data.csrf_token) throw new Error('Не получен токен защиты');
                return data.csrf_token;
            }).catch(error => {
                csrfPromise = undefined;
                throw error;
            });
        }
        return csrfPromise;
    }

    window.apiFetch = async function(path, options = {}) {
        const url = new URL(path, window.location.origin);
        if (url.origin !== window.location.origin) {
            throw new Error('API-запрос должен оставаться на текущем сайте');
        }
        const method = (options.method || 'GET').toUpperCase();
        const headers = new Headers(options.headers || {});
        if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
            headers.set('X-CSRF-Token', await csrfToken());
        }
        return fetch(url, {...options, method, headers, credentials: 'same-origin'});
    };

    window.apiErrorMessage = function(data, fallback = 'Не удалось выполнить запрос') {
        if (typeof data?.error === 'string') return data.error;
        if (typeof data?.detail === 'string') return data.detail;
        if (Array.isArray(data?.detail)) return 'Проверьте заполнение полей и допустимые значения';
        return fallback;
    };
})();
