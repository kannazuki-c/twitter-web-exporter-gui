// 画廊模式
import { getCookie, setCookie, escapeHtml, safeHttpUrl } from './utils.js';

// 灯箱底部信息栏的高度。视频要上下各留出这么多，既保持居中，进度条也不会被信息栏盖住
const INFO_BAR_HEIGHT = 68;
const CAPTION_HEIGHT = 44;
const CAPTION_HEIGHT_COMPACT = 24;
// 与 app.css 里 .pswp-caption 的媒体查询一致：矮屏（手机横屏）正文只显示一行
const COMPACT_VIEWPORT_HEIGHT = 500;

const MENU_ICONS = {
    author: ['M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z'],
    refresh: ['M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15'],
    locate: [
        'M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z',
        'M15 11a3 3 0 11-6 0 3 3 0 016 0z'
    ],
    external: ['M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14'],
};

function menuIcon(name) {
    const paths = MENU_ICONS[name]
        .map(d => `<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="${d}"></path>`)
        .join('');
    return `<svg class="pswp-menu-icon" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;
}

// 推文末尾的 t.co 是媒体本身的短链接，放在图片下面没有意义
function captionText(media) {
    return String((media && media.full_text) || '').replace(/(?:\s*https:\/\/t\.co\/\w+)+\s*$/, '').trim();
}

// 展开的正文自己滚动，滚到头或者内容不够长时不能把滚动传给灯箱后面的列表。
// overscroll-behavior 只对确实有溢出的元素生效，所以这里自己判断。只作用于这一个元素
function keepScrollInside(el) {
    const blocked = (deltaY) => {
        const atTop = el.scrollTop <= 0;
        const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
        return (deltaY < 0 && atTop) || (deltaY > 0 && atBottom);
    };

    // PhotoSwipe 在外层拦截了滚轮，不让它收到，正文才滚得动
    el.addEventListener('wheel', (e) => {
        e.stopPropagation();
        if (blocked(e.deltaY)) e.preventDefault();
    }, { passive: false });

    let lastY = 0;
    el.addEventListener('touchstart', (e) => {
        lastY = e.touches[0].clientY;
    }, { passive: true });
    el.addEventListener('touchmove', (e) => {
        const y = e.touches[0].clientY;
        // 手指向上移动对应内容向下滚动
        const deltaY = lastY - y;
        lastY = y;
        if (e.cancelable && blocked(deltaY)) e.preventDefault();
    }, { passive: false });
}

function safeAreaBottom() {
    const probe = document.createElement('div');
    probe.style.cssText = 'position: fixed; bottom: 0; height: 0; visibility: hidden; padding-bottom: env(safe-area-inset-bottom);';
    document.body.appendChild(probe);
    const height = probe.offsetHeight;
    probe.remove();
    return height;
}

export default {

    // ===== 画廊模式相关方法 =====

    // 切换视图模式
    toggleViewMode() {
        if (this.viewMode === 'timeline') {
            this.viewMode = 'gallery';
            // 有搜索/筛选/作者筛选时：切换模式必须从第 1 页开始，避免把旧页码带到新结果集里
            if (this.isSearchMode || this.isFilterMode || this.isAuthorFilterMode) {
                this.galleryPage = 1;
                this.loadGalleryMedia(1);
                return;
            }

            // 无搜索/筛选/作者筛选：保持画廊模式当前页（避免切换时页码被重置）
            let targetPage = this.galleryPage || 1;
            try {
                const saved = getCookie('twegui_lastGalleryPage');
                if (saved) {
                    const pageNum = parseInt(saved);
                    if (!isNaN(pageNum) && pageNum >= 1) {
                        targetPage = pageNum;
                        this.galleryPage = pageNum;
                    }
                }
            } catch (e) {
                // 忽略读取错误
            }
            this.loadGalleryMedia(targetPage);
        } else {
            this.viewMode = 'timeline';
            // 有搜索/筛选/作者筛选时：切换模式必须从第 1 页开始，避免把旧页码带到新结果集里
            if (this.isSearchMode || this.isFilterMode || this.isAuthorFilterMode) {
                this.currentPage = 1;
                this.loadTweets(1);
                return;
            }

            // 无搜索/筛选/作者筛选：保持时间线模式当前页（避免切换时页码被重置）
            let targetPage = this.currentPage || 1;
            try {
                const saved = getCookie('twegui_lastTimelinePage');
                if (saved) {
                    const pageNum = parseInt(saved);
                    if (!isNaN(pageNum) && pageNum >= 1) {
                        targetPage = pageNum;
                        this.currentPage = pageNum;
                    }
                }
            } catch (e) {
                // 忽略读取错误
            }
            this.loadTweets(targetPage);
        }
    },

    // 加载画廊媒体
    async loadGalleryMedia(page, updateUrl = true) {
        if (this.singleVideoLightbox) {
            try { this.singleVideoLightbox.destroy(); } catch (e) {}
            this.singleVideoLightbox = null;
        }
        this.prepareScrollBehaviorBeforeReload();
        this.lockMainContentHeightForLoading();
        this.loading = true;
        try {
            let url = `/api/media?page=${page}&per_page=${this.galleryPerPage}&type=${this.galleryMediaType}`;

            // 如果是搜索模式，添加搜索参数（画廊模式也要跟随搜索结果）
            if (this.isSearchMode && this.currentSearchKeyword) {
                url += `&q=${encodeURIComponent(this.currentSearchKeyword)}`;
                if (this.searchInName) url += '&in_name=1';
                if (this.searchInScreenName) url += '&in_screen_name=1';
                if (this.searchInText) url += '&in_text=1';
            }

            // 如果是筛选模式，添加筛选参数（画廊模式也要跟随筛选结果）
            if (this.isFilterMode) {
                url += '&has_undownloaded_media=1';
            }

            // 如果是作者筛选模式，添加作者筛选参数（画廊模式也要跟随）
            if (this.isAuthorFilterMode && this.authorFilterKey && this.authorFilterValue) {
                url += `&author_key=${encodeURIComponent(this.authorFilterKey)}&author_value=${encodeURIComponent(this.authorFilterValue)}`;
            }

            if (this.isTagFilterMode && this.tagFilterId) {
                url += `&tag=${this.tagFilterId}`;
            }

            const response = await fetch(url);
            const data = await response.json();

            this.galleryMedia = data.media;
            this.galleryPage = data.page;
            // 显式写入 cookie（iOS Safari 在恢复/后台场景下更稳定）
            try {
                const pageNum = parseInt(data.page);
                if (!isNaN(pageNum) && pageNum >= 1) {
                    setCookie('twegui_lastGalleryPage', pageNum);
                }
            } catch (e) {
                // 忽略写入错误
            }
            this.galleryTotalPages = data.total_pages;
            this.galleryTotalCount = data.total;
            this.galleryHasPrev = data.has_prev;
            this.galleryHasNext = data.has_next;

            // 更新 URL
            if (updateUrl) {
                const newUrl = this.buildListUrl(page, null);
                history.pushState({ page: page, mode: 'gallery', focus: null }, '', newUrl);
            }

            // 初始化 PhotoSwipe
            this.$nextTick(() => {
                this.scrollToTopAfterReloadIfEnabled();
                this.initGalleryPhotoSwipe();
            });
        } catch (error) {
            console.error('加载画廊媒体失败:', error);
        } finally {
            this.loading = false;
            this.releaseMainContentHeightLock();
        }
    },

    // 设置画廊媒体类型筛选
    setGalleryMediaType(type) {
        if (this.galleryMediaType === type) return;
        this.galleryMediaType = type;
        this.loadGalleryMedia(1);
    },

    // 跳转画廊页面
    goToGalleryPage(page) {
        if (page < 1 || page > this.galleryTotalPages) return;
        this.loadGalleryMedia(page);
    },

    // 处理画廊页码跳转
    handleGalleryJumpToPage() {
        const page = parseInt(this.galleryJumpToPage);
        if (!isNaN(page) && page >= 1 && page <= this.galleryTotalPages) {
            this.goToGalleryPage(page);
        }
    },

    // 处理画廊每页数量变更
    handleGalleryPerPageChange() {
        // 验证每页数量范围
        if (this.galleryPerPage < 50) {
            this.galleryPerPage = 50;
        } else if (this.galleryPerPage > 1000) {
            this.galleryPerPage = 1000;
        }
        // 重新加载第1页
        this.loadGalleryMedia(1);
    },

    // 从画廊模式定位到时间线中的推文
    async locateMediaInTimeline(tweetId) {
        if (!tweetId) return;

        try {
            // 关闭 PhotoSwipe
            if (this.photoswipeInstances['gallery-main'] && this.photoswipeInstances['gallery-main'].pswp) {
                this.photoswipeInstances['gallery-main'].pswp.close();
            }

            // 调用定位 API
            const response = await fetch(`/api/tweet/${tweetId}/locate?per_page=${this.perPage}`);
            const data = await response.json();

            if (response.ok && data.success) {
                // 切换到时间线模式
                this.viewMode = 'timeline';

                // 清除搜索/筛选模式（locate 算出的页码基于未筛选的时间线）
                this.clearTagFilter();
                this.isAuthorFilterMode = false;
                this.authorFilterKey = '';
                this.authorFilterValue = '';
                this.isSearchMode = false;
                this.isFilterMode = false;
                this.currentSearchKeyword = '';
                this.searchKeyword = '';
                this.filterUndownloadedMedia = false;

                // 跳转到推文所在的页面
                this.pendingFocusTweetId = tweetId;
                this.nextUrlFocusTweetId = tweetId;
                await this.loadTweets(data.page);
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_locate_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('定位推文失败:', error);
            alert(this.getTranslation('web_locate_failed').replace('{error}', error.message));
        }
    },

    // 初始化画廊 PhotoSwipe
    initGalleryPhotoSwipe() {
        // 销毁旧的实例
        if (this.photoswipeInstances['gallery-main']) {
            this.photoswipeInstances['gallery-main'].destroy();
        }

        const galleryElement = document.getElementById('gallery-main');
        if (!galleryElement || this.galleryMedia.length === 0) return;

        // 动态导入 PhotoSwipe 模块和视频插件
        Promise.all([
            import('/res/vendor/photoswipe-lightbox-5.4.4.esm.js'),
            import('/res/photoswipe-video-plugin.esm.js')
        ]).then(([lightboxModule, videoPluginModule]) => {
            const PhotoSwipeLightbox = lightboxModule.default;
            const PhotoSwipeVideoPlugin = videoPluginModule.default;

            const safeArea = safeAreaBottom();

            const lightbox = new PhotoSwipeLightbox({
                gallery: '#gallery-main',
                children: 'a',

                // 图片保持全屏居中，信息栏叠在上面；视频的控件在底部，上下对称留空
                paddingFn: (viewportSize, itemData, index) => {
                    const media = this.galleryMedia[index];
                    if (!media || media.type !== 'video') {
                        return { top: 0, left: 0, right: 0, bottom: 0 };
                    }
                    const compact = viewportSize.y < COMPACT_VIEWPORT_HEIGHT;
                    const caption = captionText(media)
                        ? (compact ? CAPTION_HEIGHT_COMPACT : CAPTION_HEIGHT)
                        : 0;
                    const clearance = INFO_BAR_HEIGHT + caption + safeArea;
                    return { top: clearance, left: 0, right: 0, bottom: clearance };
                },
                pswpModule: () => import('/res/vendor/photoswipe-5.4.4.esm.js'),

                // 淡入淡出动画
                showHideAnimationType: 'fade',

                // 缩放配置
                initialZoomLevel: 'fit',
                secondaryZoomLevel: 1.0,
                maxZoomLevel: 3,

                // 视觉效果
                bgOpacity: 0.95,
                spacing: 0.1,

                // 交互行为
                allowPanToNext: true,
                loop: true,
                pinchToClose: true,
                closeOnVerticalDrag: true
            });

            // 初始化视频插件（必须在 lightbox.init() 之前）
            // 插件会自动处理视频的播放/暂停、防止拖拽干扰等
            new PhotoSwipeVideoPlugin(lightbox, {
                autoplay: true,  // 滑动到视频时自动播放
                preventDragOffset: 40  // 防止在视频控制区域拖拽
            });

                // 动态获取图片/视频信息（优先使用后端返回的尺寸，避免 lazy 未加载时比例错误）
                lightbox.addFilter('domItemData', (itemData, element, linkEl) => {
                    if (linkEl) {
                        const index = Array.from(galleryElement.querySelectorAll('a')).indexOf(linkEl);
                        const media = this.galleryMedia[index];

                        if (media) {
                            if (media.type === 'video') {
                                itemData.type = 'video';
                                itemData.videoSrc = media.local_url;
                                itemData.w = media.width || 1920;
                                itemData.h = media.height || 1080;
                                itemData._dimensionSource = (media.width && media.height) ? 'backend' : 'default';
                                itemData._dimensionW = itemData.w;
                                itemData._dimensionH = itemData.h;
                                // iOS Safari 对 video.poster 非图片 URL（例如 .mp4）非常敏感，可能导致控件/播放状态异常
                                const posterSrc = media.thumbnail_fallback_url || media.thumbnail_url;
                                if (posterSrc && /\.(png|jpe?g|webp|gif)(\?|#|$)/i.test(posterSrc)) {
                                    itemData.msrc = posterSrc;
                                } else {
                                    delete itemData.msrc;
                                }
                            } else {
                                itemData.src = media.local_url;
                                let w = media.width, h = media.height;
                                let source = 'backend';
                                if (!w || !h) {
                                    const imgEl = linkEl.querySelector('img');
                                    if (imgEl && imgEl.naturalWidth && imgEl.naturalHeight) {
                                        w = imgEl.naturalWidth;
                                        h = imgEl.naturalHeight;
                                        source = 'dom';
                                    }
                                }
                                if (!w || !h) {
                                    w = 1920; h = 1080;
                                    source = 'fallback';
                                }
                                itemData.w = w;
                                itemData.h = h;
                                itemData._dimensionSource = source;
                                itemData._dimensionW = w;
                                itemData._dimensionH = h;
                                itemData.msrc = (linkEl.querySelector('img') || {}).src || media.thumbnail_url;
                                itemData.thumbCropped = true;
                            }
                        }
                    }
                    return itemData;
                });

            // 添加来源推文信息到 UI
            lightbox.on('uiRegister', () => {
                lightbox.pswp.ui.registerElement({
                    name: 'source-tweet-info',
                    order: 9,
                    isButton: false,
                    appendTo: 'wrapper',
                    html: '<div class="pswp-source-info"></div>',
                    onInit: (el, pswp) => {
                        let captionExpanded = false;

                        const closeMoreMenu = () => {
                            const menu = el.querySelector('[data-role="pswpMoreMenu"]');
                            const btn = el.querySelector('[data-action="pswpMoreToggle"]');
                            if (menu) menu.style.display = 'none';
                            if (btn) btn.setAttribute('aria-expanded', 'false');
                        };

                        const render = () => {
                            const media = this.galleryMedia[pswp.currIndex];
                            if (!media) return;

                            const caption = captionText(media);
                            const slideData = pswp.currSlide?.data;
                            const dimSrc = slideData?._dimensionSource;
                            const dimW = slideData?._dimensionW;
                            const dimH = slideData?._dimensionH;
                            const dimLabel = (dimSrc && dimW && dimH)
                                ? `${dimW}×${dimH} (${dimSrc === 'backend' ? '后端' : dimSrc === 'dom' ? 'DOM' : dimSrc === 'default' ? '默认' : '兜底'})`
                                : '';

                            const infoBarStyle = (() => {
                                const parts = [
                                    'position: absolute',
                                    'left: 0',
                                    'right: 0',
                                    'bottom: 0',
                                    'padding: 12px 16px',
                                    'padding-bottom: 12px',
                                    'padding-bottom: calc(12px + env(safe-area-inset-bottom))',
                                    // 信息栏可能叠在浅色图片上，文字所在的位置要足够暗
                                    'background: linear-gradient(transparent, rgba(0,0,0,0.65) 25%, rgba(0,0,0,0.85))',
                                    'color: white',
                                    'font-size: 14px',
                                    'display: flex',
                                    'align-items: flex-end',
                                    'justify-content: space-between',
                                    'gap: 12px',
                                    // 关键：不拦截底部手势，让 iOS 视频进度条可以拖动
                                    'pointer-events: none'
                                ];
                                return parts.join('; ');
                            })();

                            // 切换媒体时会重新渲染，菜单默认关闭
                            el.innerHTML = `
                                <div data-role="pswpInfoBar" style="${infoBarStyle}">
                                    <div style="display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0;">
                                        <span>@${escapeHtml(media.screen_name)} - ${escapeHtml(media.name)}</span>
                                        ${caption ? `<div data-role="pswpCaption" class="pswp-caption tweet-text${captionExpanded ? ' is-expanded' : ''}">${this.formatTweetText(caption)}</div>` : ''}
                                        <span style="font-size: 11px; color: rgba(255,255,255,0.6); display: flex; gap: 10px; align-items: baseline;">
                                            ${dimLabel ? `<span>尺寸: ${escapeHtml(dimLabel)}</span>` : ''}
                                            <button data-action="pswpCaptionToggle" class="pswp-caption-toggle" hidden></button>
                                        </span>
                                    </div>
                                    <div style="position: relative; display: flex; align-items: center; pointer-events: auto;">
                                        <button data-action="pswpMoreToggle" aria-expanded="false" style="color: #e5e7eb; background: none; border: none; cursor: pointer; font-size: 14px; padding: 0; display: inline-flex; align-items: center; pointer-events: auto;">
                                            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                                                <circle cx="12" cy="5" r="2"></circle>
                                                <circle cx="12" cy="12" r="2"></circle>
                                                <circle cx="12" cy="19" r="2"></circle>
                                            </svg>
                                        </button>
                                        <div data-role="pswpMoreMenu" style="display: none; position: absolute; right: 0; bottom: calc(100% + 8px); min-width: 200px; background: rgba(31, 41, 55, 0.95); border: 1px solid rgba(55, 65, 81, 0.95); border-radius: 10px; overflow: hidden; box-shadow: 0 10px 20px rgba(0,0,0,0.35); pointer-events: auto;">
                                            <button data-action="pswpFilterByAuthor" class="pswp-menu-item" style="color: #22d3ee;">
                                                ${menuIcon('author')}<span>${escapeHtml(this.getTranslation('web_filter_by_author'))}</span>
                                            </button>
                                            <button data-action="pswpRefreshAspectRatio" class="pswp-menu-item" style="color: #a78bfa;">
                                                ${menuIcon('refresh')}<span>${escapeHtml(this.getTranslation('web_refresh_aspect_ratio'))}</span>
                                            </button>
                                            <button data-action="pswpLocateTweet" class="pswp-menu-item" style="color: #fbbf24;">
                                                ${menuIcon('locate')}<span>${escapeHtml(this.getTranslation('web_locate_tweet'))}</span>
                                            </button>
                                            <a href="${escapeHtml(safeHttpUrl(media.tweet_url))}" target="_blank" rel="noopener" class="pswp-menu-item" style="color: #60a5fa;">
                                                ${menuIcon('external')}<span>${escapeHtml(this.getTranslation('web_view_source_tweet'))}</span>
                                            </a>
                                        </div>
                                    </div>
                                </div>
                            `;

                            // 信息栏里可点击的部分不能触发 PhotoSwipe 的拖动和点击关闭，正文展开后也要能滚动
                            el.querySelector('[data-role="pswpInfoBar"]').addEventListener('pointerdown', (e) => e.stopPropagation());

                            const captionEl = el.querySelector('[data-role="pswpCaption"]');
                            const captionToggle = el.querySelector('[data-action="pswpCaptionToggle"]');
                            if (captionEl && captionExpanded) keepScrollInside(captionEl);
                            if (captionEl && (captionExpanded || captionEl.scrollHeight > captionEl.clientHeight + 1)) {
                                captionToggle.hidden = false;
                                captionToggle.textContent = this.getTranslation(captionExpanded ? 'web_caption_collapse' : 'web_caption_expand');
                                captionToggle.addEventListener('click', (e) => {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    captionExpanded = !captionExpanded;
                                    render();
                                });
                            }

                            const toggleBtn = el.querySelector('[data-action="pswpMoreToggle"]');
                            const menu = el.querySelector('[data-role="pswpMoreMenu"]');
                            const filterBtn = el.querySelector('[data-action="pswpFilterByAuthor"]');
                            if (toggleBtn && menu) {
                                toggleBtn.addEventListener('click', (e) => {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    const isOpen = menu.style.display !== 'none';
                                    menu.style.display = isOpen ? 'none' : 'block';
                                    toggleBtn.setAttribute('aria-expanded', isOpen ? 'false' : 'true');
                                });
                            }
                            if (filterBtn) {
                                filterBtn.addEventListener('click', (e) => {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    if (window.tweetAppInstance && window.tweetAppInstance.openAuthorFilterInNewTab) {
                                        window.tweetAppInstance.openAuthorFilterInNewTab(media);
                                    }
                                    closeMoreMenu();
                                });
                            }
                            const locateBtn = el.querySelector('[data-action="pswpLocateTweet"]');
                            if (locateBtn) {
                                locateBtn.addEventListener('click', (e) => {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    if (window.tweetAppInstance && window.tweetAppInstance.locateMediaInTimeline) {
                                        window.tweetAppInstance.locateMediaInTimeline(media.tweet_id);
                                    }
                                });
                            }
                            const refreshBtn = el.querySelector('[data-action="pswpRefreshAspectRatio"]');
                            if (refreshBtn) {
                                refreshBtn.addEventListener('click', (e) => {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    closeMoreMenu();
                                    // 强制重新加载当前 slide，用最新 itemData 重算比例
                                    pswp.refreshSlideContent(pswp.currIndex);
                                });
                            }
                        };

                        const onDocClickCapture = (e) => {
                            const menu = el.querySelector('[data-role="pswpMoreMenu"]');
                            const btn = el.querySelector('[data-action="pswpMoreToggle"]');
                            if (!menu || !btn) return;
                            if (menu.style.display === 'none') return;
                            const target = e.target;
                            if (menu.contains(target) || btn.contains(target)) return;
                            closeMoreMenu();
                        };

                        document.addEventListener('click', onDocClickCapture, true);
                        pswp.on('close', () => {
                            document.removeEventListener('click', onDocClickCapture, true);
                        });

                        pswp.on('resize', () => {
                            render();
                        });

                        pswp.on('change', () => {
                            // 滑动切换媒体后，更多菜单应关闭，正文回到收起状态
                            captionExpanded = false;
                            render();
                        });

                        // 初次打开时渲染一次
                        render();
                    }
                });
            });

            lightbox.init();
            this.photoswipeInstances['gallery-main'] = lightbox;
        }).catch(error => {
            console.error('加载 PhotoSwipe 失败:', error);
        });
    },
};
