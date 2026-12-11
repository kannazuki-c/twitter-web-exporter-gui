// 工具函数

const SERVER_CONFIG = window.SERVER_CONFIG;

// 翻译函数
export function t(key, params = {}) {
    const translation = SERVER_CONFIG.translations[key] || key;
    if (Object.keys(params).length === 0) {
        return translation;
    }
    // 简单的参数替换
    let result = translation;
    for (const [k, v] of Object.entries(params)) {
        result = result.replace(`{${k}}`, v);
    }
    return result;
}

// 转义 HTML 特殊字符，所有拼接进 innerHTML / x-html 的外部数据都必须经过这里
export function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// 只允许 http(s) 链接，避免 javascript: 等协议
export function safeHttpUrl(value) {
    const url = String(value || '').trim();
    return /^https?:\/\//i.test(url) ? url : '#';
}

// Cookie 操作辅助函数
export function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) {
        const raw = parts.pop().split(';').shift();
        try {
            return decodeURIComponent(raw);
        } catch (e) {
            return raw;
        }
    }
    return null;
}

export function setCookie(name, value, days = 365) {
    const expires = new Date(Date.now() + days * 864e5).toUTCString();
    document.cookie = `${name}=${encodeURIComponent(value)}; expires=${expires}; path=/; SameSite=Lax`;
}

export function deleteCookie(name) {
    document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
}
