// 时间线：加载、翻页、聚焦、文本与头像格式化
import { setCookie, escapeHtml } from './utils.js';

export default {

    // 获取视频缩略图地址（优先 ffmpeg 生成，失败则回退 metadata 缩略图）
    getVideoThumbnailSrc(video) {
        if (!video) return this.videoPlaceholderDataUrl;
        if (video.thumbnail_url) return video.thumbnail_url;
        if (video.thumbnail_fallback_url) return video.thumbnail_fallback_url;
        return this.videoPlaceholderDataUrl;
    },

    // 视频缩略图加载失败时回退
    onVideoThumbnailError(event, video) {
        const img = event && event.target;
        if (!img) return;

        const fallback = (video && video.thumbnail_fallback_url) ? video.thumbnail_fallback_url : '';
        const currentSrc = img.getAttribute('src') || '';
        if (fallback && currentSrc !== fallback && img.dataset.fallbackApplied !== '1') {
            img.dataset.fallbackApplied = '1';
            img.src = fallback;
            return;
        }
        img.src = this.videoPlaceholderDataUrl;
    },

    // 打开单视频灯箱（仅在点击时间线视频缩略图时触发）
    async openTimelineVideoLightbox(video) {
        if (!video || !video.local_url) return;

        if (this.singleVideoLightbox) {
            try { this.singleVideoLightbox.destroy(); } catch (e) {}
            this.singleVideoLightbox = null;
        }

        try {
            if (!this.timelineVideoModules) {
                this.timelineVideoModules = Promise.all([
                    import('/res/vendor/photoswipe-lightbox-5.4.4.esm.js'),
                    import('/res/photoswipe-video-plugin.esm.js')
                ]);
            }

            const [lightboxModule, videoPluginModule] = await this.timelineVideoModules;
            const PhotoSwipeLightbox = lightboxModule.default;
            const PhotoSwipeVideoPlugin = videoPluginModule.default;

            const itemData = {
                type: 'video',
                videoSrc: video.local_url,
                w: Number(video.width) || 1920,
                h: Number(video.height) || 1080
            };
            const posterSrc = video.thumbnail_fallback_url || this.getVideoThumbnailSrc(video);
            if (posterSrc && (posterSrc.startsWith('data:image/') || /\.(png|jpe?g|webp|gif)(\?|#|$)/i.test(posterSrc))) {
                itemData.msrc = posterSrc;
            }

            const lightbox = new PhotoSwipeLightbox({
                dataSource: [itemData],
                pswpModule: () => import('/res/vendor/photoswipe-5.4.4.esm.js'),
                showHideAnimationType: 'fade',
                bgOpacity: 0.95,
                loop: false,
                allowPanToNext: false,
                pinchToClose: true,
                closeOnVerticalDrag: true
            });

            new PhotoSwipeVideoPlugin(lightbox, {
                autoplay: true,
                preventDragOffset: 40
            });

            lightbox.on('destroy', () => {
                if (this.singleVideoLightbox === lightbox) {
                    this.singleVideoLightbox = null;
                }
            });

            lightbox.init();
            this.singleVideoLightbox = lightbox;
            lightbox.loadAndOpen(0, [itemData]);
        } catch (error) {
            console.error('打开视频灯箱失败:', error);
        }
    },


    // 加载推文
    async loadTweets(page, updateUrl = true) {
        if (this.singleVideoLightbox) {
            try { this.singleVideoLightbox.destroy(); } catch (e) {}
            this.singleVideoLightbox = null;
        }
        this.prepareScrollBehaviorBeforeReload();
        this.lockMainContentHeightForLoading();
        this.loading = true;
        try {
            // 构建 URL 参数
            let url = `/api/tweets?page=${page}&per_page=${this.perPage}`;

            // 如果是搜索模式，添加搜索参数
            if (this.isSearchMode && this.currentSearchKeyword) {
                url += `&q=${encodeURIComponent(this.currentSearchKeyword)}`;
                if (this.searchInName) url += '&in_name=1';
                if (this.searchInScreenName) url += '&in_screen_name=1';
                if (this.searchInText) url += '&in_text=1';
            }

            // 如果是筛选模式，添加筛选参数
            if (this.isFilterMode) {
                url += '&has_undownloaded_media=1';
            }

            // 如果是作者筛选模式，添加作者筛选参数
            if (this.isAuthorFilterMode && this.authorFilterKey && this.authorFilterValue) {
                url += `&author_key=${encodeURIComponent(this.authorFilterKey)}&author_value=${encodeURIComponent(this.authorFilterValue)}`;
            }

            if (this.isTagFilterMode && this.tagFilterId) {
                url += `&tag=${this.tagFilterId}`;
            }

            const response = await fetch(url);
            const data = await response.json();
            this.tweets = data.tweets;
            this.currentPage = data.page;
            // 显式写入 cookie（iOS Safari 在恢复/后台场景下更稳定）
            try {
                const pageNum = parseInt(data.page);
                if (!isNaN(pageNum) && pageNum >= 1) {
                    setCookie('twegui_lastTimelinePage', pageNum);
                }
            } catch (e) {
                // 忽略写入错误
            }
            this.totalPages = data.total_pages;
            this.totalCount = data.total;
            this.hasPrev = data.has_prev;
            this.hasNext = data.has_next;
            // 更新是否允许删除
            if (data.allow_delete !== undefined) {
                this.allowDelete = data.allow_delete;
            }
            // 重置完整日期显示状态（新加载的推文默认不显示完整时间）
            this.fullDateDisplay = {};

            // 更新 URL（使用 pushState 以支持浏览器前进后退）
            if (updateUrl) {
                const focus = this.nextUrlFocusTweetId ? String(this.nextUrlFocusTweetId).trim() : null;
                const newUrl = this.buildListUrl(page, focus);
                history.pushState({ page: page, mode: 'timeline', focus: focus }, '', newUrl);
                this.nextUrlFocusTweetId = null;
            }

            // 等待 DOM 更新后初始化 PhotoSwipe，并处理待聚焦推文
            this.$nextTick(() => {
                this.scrollToTopAfterReloadIfEnabled();
                this.initPhotoSwipe();
                this.applyPendingFocusTweet();
            });
        } catch (error) {
            console.error('加载推文失败:', error);
        } finally {
            this.loading = false;
            this.releaseMainContentHeightLock();
        }
    },

    // 按设置在内容重载后回到顶部
    scrollToTopAfterReloadIfEnabled() {
        if (!this.autoScrollTopAfterReload) return;
        // 已接近顶部时不触发动画，避免轻微抖动感
        if (window.scrollY <= 8) return;
        window.scrollTo({ top: 0, left: 0, behavior: 'smooth' });
    },

    // 加载前决定滚动策略：自动回顶或保留当前滚动位置
    prepareScrollBehaviorBeforeReload() {
        this.preserveScrollAfterReload = false;
        this.reloadStartScrollY = 0;

        // 自动回顶开启时，不做“保留滚动”逻辑
        if (this.autoScrollTopAfterReload) return;

        // 定位推文场景由 focus 逻辑接管滚动，不覆盖它
        if (this.pendingFocusTweetId || this.nextUrlFocusTweetId) return;

        this.preserveScrollAfterReload = true;
        this.reloadStartScrollY = Math.max(0, window.scrollY || 0);
    },

    // loading 前记录主内容区高度，避免骨架屏造成明显高度跳变
    lockMainContentHeightForLoading() {
        if (this.loading) return;
        const el = document.getElementById('main-content-region');
        if (!el) return;
        const height = Math.round(el.getBoundingClientRect().height);
        if (height > 0) {
            this.mainContentMinHeight = height;
        }
    },

    // 新内容渲染完成后释放高度锁
    releaseMainContentHeightLock() {
        if (this.mainContentHeightUnlockTimer) {
            clearTimeout(this.mainContentHeightUnlockTimer);
            this.mainContentHeightUnlockTimer = null;
        }
        this.$nextTick(() => {
            this.mainContentHeightUnlockTimer = window.setTimeout(() => {
                this.mainContentMinHeight = 0;
                if (this.preserveScrollAfterReload) {
                    const maxScrollY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
                    const targetScrollY = Math.min(this.reloadStartScrollY, maxScrollY);
                    window.scrollTo({ top: targetScrollY, left: 0, behavior: 'auto' });
                }
                this.preserveScrollAfterReload = false;
                this.reloadStartScrollY = 0;
                this.mainContentHeightUnlockTimer = null;
            }, 160);
        });
    },

    // 将页面滚动到指定推文并短暂高亮
    focusTweetById(tweetId) {
        if (!tweetId) return false;

        const el = document.getElementById(`tweet-${tweetId}`);
        if (!el) return false;

        // 取消上一次“定位后自动校准滚动”
        try {
            if (typeof this.focusAutoAdjustCleanup === 'function') {
                this.focusAutoAdjustCleanup();
            }
        } catch (e) {
            // 忽略清理错误
        } finally {
            this.focusAutoAdjustCleanup = null;
        }

        // 本次定位的 token（用于取消过期回调）
        this.focusToken = (this.focusToken || 0) + 1;
        const token = this.focusToken;

        // 清理上一次高亮
        if (this.lastFocusedTweetId) {
            const prev = document.getElementById(`tweet-${this.lastFocusedTweetId}`);
            if (prev) prev.classList.remove('tweet-focus-highlight');
        }

        const scrollToTop = (behavior) => {
            if (this.focusToken !== token) return;
            const cur = document.getElementById(`tweet-${tweetId}`);
            if (!cur) return;
            cur.scrollIntoView({ behavior: behavior || 'auto', block: 'start' });
        };

        // 先滚一次（带动画）
        scrollToTop('smooth');

        el.classList.add('tweet-focus-highlight');
        this.lastFocusedTweetId = tweetId;

        // 如果媒体还在加载，布局可能会被“挤开”，短时间内自动校准滚动位置
        const cleanupFns = [];
        const timers = [];
        let destroyed = false;

        const safeCleanup = () => {
            if (destroyed) return;
            destroyed = true;
            timers.forEach(t => clearTimeout(t));
            cleanupFns.forEach(fn => {
                try { fn(); } catch (e) {}
            });
        };

        const scheduleAdjust = (() => {
            let raf = 0;
            return () => {
                if (this.focusToken !== token) return;
                if (raf) cancelAnimationFrame(raf);
                raf = requestAnimationFrame(() => {
                    raf = 0;
                    // 用 instant，避免反复动画抖动
                    scrollToTop('auto');
                });
                cleanupFns.push(() => {
                    if (raf) cancelAnimationFrame(raf);
                    raf = 0;
                });
            };
        })();

        // 两次延迟校准（覆盖“媒体刚出现/刚计算尺寸”的常见场景）
        timers.push(setTimeout(() => scheduleAdjust(), 250));
        timers.push(setTimeout(() => scheduleAdjust(), 900));

        // 监听该推文内部媒体加载事件（图片）
        const mediaEls = el.querySelectorAll('img');
        mediaEls.forEach((m) => {
            if (!m) return;

            if (m.tagName === 'IMG') {
                // 已加载完成则跳过监听
                if (m.complete && m.naturalWidth > 0) return;
                const onDone = () => scheduleAdjust();
                m.addEventListener('load', onDone, { once: true });
                m.addEventListener('error', onDone, { once: true });
                cleanupFns.push(() => {
                    m.removeEventListener('load', onDone);
                    m.removeEventListener('error', onDone);
                });
                return;
            }
        });

        // 额外：观察尺寸变化（媒体加载导致容器高度变化时更稳）
        if (typeof ResizeObserver !== 'undefined') {
            const ro = new ResizeObserver(() => scheduleAdjust());
            ro.observe(el);
            cleanupFns.push(() => ro.disconnect());
        }

        // 超时停止自动校准，避免长期监听
        timers.push(setTimeout(() => safeCleanup(), 4000));
        this.focusAutoAdjustCleanup = safeCleanup;

        // 一段时间后移除高亮，避免一直闪
        window.setTimeout(() => {
            const cur = document.getElementById(`tweet-${tweetId}`);
            if (cur) cur.classList.remove('tweet-focus-highlight');
            if (this.lastFocusedTweetId === tweetId) this.lastFocusedTweetId = null;
        }, 2500);

        return true;
    },

    // 如果有 pendingFocusTweetId，在 DOM 就绪后执行一次聚焦
    applyPendingFocusTweet() {
        if (!this.pendingFocusTweetId) return;
        const id = this.pendingFocusTweetId;
        this.pendingFocusTweetId = null;
        this.focusTweetById(id);
    },

    // 初始化 PhotoSwipe
    initPhotoSwipe() {
        // 销毁旧的实例
        Object.values(this.photoswipeInstances).forEach(instance => {
            if (instance) instance.destroy();
        });
        this.photoswipeInstances = {};

        // 收集所有需要初始化的画廊
        const galleries = [];

        this.tweets.forEach(tweet => {
            // 主推文图片
            if (tweet.photos && tweet.photos.length > 0) {
                galleries.push({
                    id: `gallery-${tweet.id}`,
                    photos: tweet.photos
                });
            }
            // 引用推文图片
            if (tweet.quoted_tweet && tweet.quoted_tweet.photos && tweet.quoted_tweet.photos.length > 0) {
                galleries.push({
                    id: `quoted-gallery-${tweet.id}`,
                    photos: tweet.quoted_tweet.photos
                });
            }
        });

        // 为每个画廊初始化 PhotoSwipe
        galleries.forEach(({ id: galleryId }) => {
            const galleryElement = document.getElementById(galleryId);

            if (galleryElement) {
                // 动态导入 PhotoSwipe 模块
                import('/res/vendor/photoswipe-lightbox-5.4.4.esm.js')
                    .then(module => {
                        const PhotoSwipeLightbox = module.default;
                        const lightbox = new PhotoSwipeLightbox({
                            gallery: `#${galleryId}`,
                            children: 'a',
                            pswpModule: () => import('/res/vendor/photoswipe-5.4.4.esm.js'),

                            // 使用淡入淡出动画，避免从裁剪缩略图的缩放问题
                            showHideAnimationType: 'fade',

                            // 保持图片原始比例的配置
                            initialZoomLevel: 'fit',  // 初始缩放级别：适应屏幕，保持完整图片
                            secondaryZoomLevel: 1.0,  // 二次点击缩放级别：1.0倍
                            maxZoomLevel: 3,          // 最大缩放级别：3倍

                            // 点击和触摸行为
                            doubleTapAction: 'zoom',           // 双击时缩放（保留双击放大功能）

                            // 视觉效果
                            bgOpacity: 0.95,          // 背景透明度
                            spacing: 0.1,             // 图片之间的间距

                            // 交互行为
                            allowPanToNext: true,     // 允许拖动到下一张
                            loop: true,               // 循环浏览
                            pinchToClose: true,       // 捏合关闭
                            closeOnVerticalDrag: true // 垂直拖动关闭
                        });

                        // 动态获取图片真实尺寸，保持原比例
                        lightbox.addFilter('domItemData', (itemData, element, linkEl) => {
                            if (linkEl) {
                                const imgEl = linkEl.querySelector('img');
                                if (imgEl) {
                                    // 使用图片的自然尺寸
                                    itemData.src = linkEl.href;
                                    // 如果图片已加载，使用自然尺寸；否则使用默认值
                                    if (imgEl.naturalWidth && imgEl.naturalHeight) {
                                        itemData.w = imgEl.naturalWidth;
                                        itemData.h = imgEl.naturalHeight;
                                    }
                                    itemData.msrc = imgEl.src;
                                    itemData.thumbCropped = true;
                                }
                            }
                            return itemData;
                        });

                        // 在图片内容加载完成后更新尺寸（处理懒加载的情况）
                        lightbox.on('contentLoad', (e) => {
                            const { content } = e;
                            if (content.type === 'image') {
                                const img = new Image();
                                img.onload = () => {
                                    content.data.w = img.naturalWidth;
                                    content.data.h = img.naturalHeight;
                                };
                                img.src = content.data.src;
                            }
                        });

                        lightbox.init();
                        this.photoswipeInstances[galleryId] = lightbox;
                    })
                    .catch(error => {
                        console.error('加载 PhotoSwipe 失败:', error);
                    });
            }
        });
    },

    // 跳转页面
    goToPage(page) {
        if (page < 1 || page > this.totalPages) return;
        this.loadTweets(page);
    },

    // 按当前视图跳转页面（时间线/画廊）
    goToActivePage(page) {
        if (this.viewMode === 'gallery') {
            this.goToGalleryPage(page);
        } else {
            this.goToPage(page);
        }
    },

    // 随机跳转到一页（根据当前视图模式）
    goToRandomPage() {
        if (this.viewMode === 'gallery') {
            if (this.galleryTotalPages <= 1) return;
            const page = Math.floor(Math.random() * this.galleryTotalPages) + 1;
            this.goToGalleryPage(page);
        } else {
            if (this.totalPages <= 1) return;
            const page = Math.floor(Math.random() * this.totalPages) + 1;
            this.goToPage(page);
        }
    },

    // 处理页码跳转
    handleJumpToPage() {
        const page = parseInt(this.jumpToPage);
        if (!isNaN(page) && page >= 1 && page <= this.totalPages) {
            this.goToPage(page);
            this.jumpToPage = null;
        }
    },

    // 处理每页数量变更
    handlePerPageChange() {
        // 验证每页数量范围
        if (this.perPage < 1) {
            this.perPage = 1;
        } else if (this.perPage > 200) {
            this.perPage = 200;
        }
        // 重新加载第1页（因为每页数量改变后，当前页可能不存在）
        this.loadTweets(1);
    },

    // 切换完整日期显示状态
    toggleFullDate(tweetId) {
        this.fullDateDisplay[tweetId] = !this.fullDateDisplay[tweetId];
    },

    // 格式化完整日期（如：2025年11月9日 13:19）
    formatFullDate(date) {
        const year = date.getFullYear();
        const month = date.getMonth() + 1;
        const day = date.getDate();
        const hour = String(date.getHours()).padStart(2, '0');
        const minute = String(date.getMinutes()).padStart(2, '0');

        if (SERVER_CONFIG.currentLang === 'zh-CN') {
            return `${year}年${month}月${day}日 ${hour}:${minute}`;
        } else {
            const monthNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                               'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
            return `${monthNames[month - 1]} ${day}, ${year} ${hour}:${minute}`;
        }
    },

    // 格式化日期（timestamp 为毫秒时间戳）
    formatDate(timestamp, tweetId) {
        if (!timestamp) return '';

        const date = new Date(timestamp);
        const now = new Date();
        const diff = now - date;
        const showFull = this.fullDateDisplay[tweetId];

        // 7天内可以显示相对时间，超过7天只显示完整日期
        const canShowRelative = diff < 604800000;

        // 用户点击切换或超过7天时，显示完整日期
        if (showFull || !canShowRelative) {
            return this.formatFullDate(date);
        }

        // 显示相对时间
        // 小于1小时
        if (diff < 3600000) {
            const mins = Math.floor(diff / 60000);
            if (mins <= 0) {
                return this.getTranslation('web_just_now');
            }
            return this.getTranslation('web_minutes_ago').replace('{mins}', mins);
        }
        // 小于24小时
        if (diff < 86400000) {
            const hours = Math.floor(diff / 3600000);
            return this.getTranslation('web_hours_ago').replace('{hours}', hours);
        }
        // 小于7天
        const days = Math.floor(diff / 86400000);
        return this.getTranslation('web_days_ago').replace('{days}', days);
    },

    // 格式化数字
    formatNumber(num) {
        if (!num) return '0';
        if (num >= 1000000) {
            return (num / 1000000).toFixed(1) + 'M';
        }
        if (num >= 1000) {
            return (num / 1000).toFixed(1) + 'K';
        }
        return num.toString();
    },

    // 格式化推文文本（将URL转为链接）
    formatTweetText(text) {
        if (!text) return '';
        // Twitter legacy.full_text 已把 & < > 编码为实体，先还原，避免二次转义显示成 &amp;
        const plain = String(text)
            .replace(/&lt;/g, '<')
            .replace(/&gt;/g, '>')
            .replace(/&amp;/g, '&');
        // 一次性切分 URL / @提及 / #话题，每段单独转义后再拼接
        const tokenRe = /(https?:\/\/[^\s"'<>]+)|@(\w+)|#(\w+)/g;
        let html = '';
        let lastIndex = 0;
        let match;
        while ((match = tokenRe.exec(plain)) !== null) {
            html += escapeHtml(plain.slice(lastIndex, match.index));
            let href;
            if (match[1]) {
                href = match[1];
            } else if (match[2]) {
                href = `https://twitter.com/${match[2]}`;
            } else {
                href = `https://twitter.com/hashtag/${match[3]}`;
            }
            html += `<a href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(match[0])}</a>`;
            lastIndex = tokenRe.lastIndex;
        }
        html += escapeHtml(plain.slice(lastIndex));
        return html;
    },

    // 获取头像 URL（根据来源设置）
    getProfileImageUrl(tweet) {
        if (this.avatarSource === 'local' || this.avatarSource === 'mixed') {
            // 本地模式或混合模式：优先使用本地头像
            if (tweet.user_id) {
                return `/profile/${tweet.user_id}`;
            }
            // 没有 user_id，返回默认头像
            return '/res/default_profile.png';
        } else {
            // 使用 Twitter CDN
            return tweet.profile_image_url || 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png';
        }
    },

    // 获取引用推文头像 URL
    getQuotedProfileImageUrl(quotedTweet) {
        if (!quotedTweet) return '/res/default_profile.png';

        if (this.avatarSource === 'local' || this.avatarSource === 'mixed') {
            // 本地模式或混合模式：优先使用本地头像
            if (quotedTweet.user_id) {
                return `/profile/${quotedTweet.user_id}`;
            }
            return '/res/default_profile.png';
        } else {
            // 使用 Twitter CDN
            return quotedTweet.profile_image_url || 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png';
        }
    },

    // 处理头像加载失败
    handleAvatarError(event, tweet) {
        const img = event.target;
        const currentSrc = img.src;

        if (this.avatarSource === 'mixed' && currentSrc.includes('/profile/')) {
            // 混合模式下，本地头像加载失败，尝试 Twitter CDN
            img.src = tweet.profile_image_url || 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png';
        } else if (this.avatarSource === 'local') {
            // 本地模式下，使用本地默认头像
            img.src = '/res/default_profile.png';
        } else {
            // Twitter 模式或混合模式的第二次失败，使用 Twitter 默认头像
            img.src = 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png';
        }
    },

    // 处理引用推文头像加载失败
    handleQuotedAvatarError(event, quotedTweet) {
        const img = event.target;
        const currentSrc = img.src;

        if (this.avatarSource === 'mixed' && currentSrc.includes('/profile/')) {
            // 混合模式下，本地头像加载失败，尝试 Twitter CDN
            img.src = quotedTweet?.profile_image_url || 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png';
        } else if (this.avatarSource === 'local') {
            // 本地模式下，使用本地默认头像
            img.src = '/res/default_profile.png';
        } else {
            // Twitter 模式或混合模式的第二次失败，使用 Twitter 默认头像
            img.src = 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png';
        }
    },
};
