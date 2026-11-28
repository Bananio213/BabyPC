// Read-only adapter for official Telegram Web K. Selectors verified against
// https://github.com/morethanwords/tweb/tree/master/src/components/chat
(function (targetId, captureAfter, pendingIds) {
    'use strict';
    const result = {state: 'choose_chat', peer_id: 0, name: '', messages: [],
        document_id: String(performance.timeOrigin), ready: false};
    if (location.origin !== 'https://web.telegram.org' || location.pathname !== '/k/') {
        result.state = 'wrong_origin';
        return JSON.stringify(result);
    }
    if (!navigator.onLine) {
        result.state = 'offline';
        return JSON.stringify(result);
    }
    const visible = element => element && !element.closest('[hidden]') &&
        getComputedStyle(element).display !== 'none' &&
        getComputedStyle(element).visibility !== 'hidden' && element.getClientRects().length > 0;
    const chats = [...document.querySelectorAll('.chat.tabs-tab.active[data-type="chat"]')]
        .filter(visible);
    if (chats.length !== 1) {
        result.state = [...document.querySelectorAll('#auth-pages, #page-auth, .page-auth')]
            .some(visible) ? 'login' : 'choose_chat';
        return JSON.stringify(result);
    }
    const chat = chats[0];
    const avatar = chat.querySelector('.topbar .person-avatar[data-peer-id]');
    const peerId = Number(avatar?.dataset.peerId);
    if (!Number.isSafeInteger(peerId) || peerId <= 0 || avatar?.dataset.threadId) {
        result.state = 'personal_chat_only';
        return JSON.stringify(result);
    }
    result.peer_id = peerId;
    result.name = (chat.querySelector('.topbar .user-title')?.textContent || '').trim().slice(0, 200);
    const bubbles = chat.querySelector('.bubbles');
    const inner = bubbles?.querySelector('.bubbles-inner:not(.bubbles-remover)');
    if (!inner || bubbles.querySelector(':scope > .preloader-container')) {
        result.state = 'loading';
        return JSON.stringify(result);
    }
    if (!bubbles.classList.contains('scrolled-down')) {
        result.state = 'scroll_to_bottom';
        return JSON.stringify(result);
    }
    result.ready = true;
    result.state = 'ready';
    // Reading message bodies is restricted to the explicitly selected person.
    if (peerId !== targetId) return JSON.stringify(result);
    const pending = new Set(pendingIds);
    let captureBudget = 8;
    let scanBudget = 72; // Cover all 64 pending IDs, with room for newly arrived media.
    const captureSticker = wrapper => {
        if (!wrapper || captureBudget <= 0 || scanBudget <= 0) return '';
        scanBudget--;
        // The wrapper is the actual message attachment, never a reply or emoji.
        const media = [...wrapper.querySelectorAll('img, canvas, video')]
            .filter(node => visible(node) && node.closest('.bubble') === wrapper.closest('.bubble') &&
                !node.closest('.custom-emoji, .reply, .webpage, .reactions, .poll'))
            .sort((a, b) => Number(a.classList.contains('thumbnail')) - Number(b.classList.contains('thumbnail')));
        for (const source of media) {
            let width = 0, height = 0;
            if (source instanceof HTMLImageElement && source.complete) {
                width = source.naturalWidth;
                height = source.naturalHeight;
            } else if (source instanceof HTMLVideoElement && source.readyState >= 2) {
                width = source.videoWidth;
                height = source.videoHeight;
            } else if (source instanceof HTMLCanvasElement) {
                width = source.width;
                height = source.height;
            }
            if (!width || !height) continue;
            try {
                const ratio = Math.min(1, 256 / width, 256 / height);
                const frame = document.createElement('canvas');
                frame.width = Math.max(1, Math.round(width * ratio));
                frame.height = Math.max(1, Math.round(height * ratio));
                const context = frame.getContext('2d', {willReadFrequently: true});
                if (!context) continue;
                context.drawImage(source, 0, 0, frame.width, frame.height);
                const pixels = context.getImageData(0, 0, frame.width, frame.height).data;
                // Worker-rendered animated canvases may be mounted before their first frame.
                let hasVisiblePixel = false;
                for (let index = 3; index < pixels.length; index += 4) {
                    if (pixels[index] !== 0) { hasVisiblePixel = true; break; }
                }
                if (!hasVisiblePixel) continue;
                const data = frame.toDataURL('image/png');
                if (data.length <= 699074) {
                    // Unready media must not spend the budget reserved for ready frames.
                    captureBudget--;
                    return data;
                }
            } catch (_error) {
                // A not-yet-presented/tainted frame is retried, without fetching its URL.
            }
        }
        return '';
    };
    const rows = [...inner.querySelectorAll('.bubble[data-peer-id][data-mid]')];
    for (const bubble of rows.slice(-4096)) {
        if (Number(bubble.dataset.peerId) !== peerId) continue;
        const id = Number(bubble.dataset.mid);
        if (!Number.isSafeInteger(id) || id <= 0) continue;
        const incoming = bubble.classList.contains('is-in') &&
            !bubble.classList.contains('is-out') && !bubble.classList.contains('is-outgoing') &&
            !bubble.classList.contains('service') && !bubble.classList.contains('is-sponsored');
        const isSticker = bubble.classList.contains('sticker') && !bubble.classList.contains('emoji-big');
        if (incoming && isSticker) {
            const wrapper = [...bubble.querySelectorAll('.bubble-content > .attachment.media-sticker-wrapper[data-doc-id]')]
                .find(node => !node.closest('.reply, .webpage, .custom-emoji, .poll, .reactions'));
            const data = (id > captureAfter || pending.has(id)) ? captureSticker(wrapper) : '';
            result.messages.push({id, incoming, text: '', kind: 'sticker',
                sticker_data: data, sticker_pending: !data});
            continue;
        }
        let text = '';
        const body = bubble.querySelector('.bubble-content > .message');
        if (incoming && body) {
            const clone = body.cloneNode(true);
            clone.querySelectorAll('.time, .message-info, .reply, .reactions, .clearfix, ' +
                '.document, .audio, .webpage, .poll, .reply-markup, button, script, style')
                .forEach(node => node.remove());
            clone.querySelectorAll('img[alt]').forEach(node => node.replaceWith(node.alt));
            clone.querySelectorAll('br').forEach(node => node.replaceWith('\n'));
            clone.querySelectorAll('p, div, li').forEach(node => node.append('\n'));
            text = (clone.textContent || '').replace(/\u200b/g, '').trim().slice(0, 4096);
        }
        result.messages.push({id, incoming, text});
    }
    return JSON.stringify(result);
})(__TARGET_ID__, __CAPTURE_AFTER__, __PENDING_IDS__);
