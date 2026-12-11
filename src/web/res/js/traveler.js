// 穿越模式：拖动快速跳页

export default {

    // 穿越模式 - 开始
    startTravelerMode(event) {
        const totalPages = this.getTravelerTotalPages();
        if (totalPages <= 1) return;

        this.travelerMode = true;
        this.travelerPage = this.getTravelerCurrentPage();
        this.travelerInCancelZone = false;
        document.documentElement.classList.add('modal-open');

        // 获取起始位置
        if (event.type === 'touchstart') {
            this.travelerStartX = event.touches[0].clientX;
        } else {
            this.travelerStartX = event.clientX;
        }
    },

    // 穿越模式 - 更新页码
    updateTravelerPage(event) {
        if (!this.travelerMode) return;
        const totalPages = this.getTravelerTotalPages();

        let clientX, clientY;
        if (event.type === 'touchmove') {
            clientX = event.touches[0].clientX;
            clientY = event.touches[0].clientY;
        } else {
            clientX = event.clientX;
            clientY = event.clientY;
        }

        // 检测是否在取消区域（屏幕底部 80px）
        this.travelerInCancelZone = clientY > window.innerHeight - 80;

        // 根据横向位置计算页码
        // 屏幕最左边是第1页，最右边是最后一页
        const screenWidth = window.innerWidth;
        const padding = 20; // 左右留一些边距
        const effectiveWidth = screenWidth - padding * 2;
        const relativeX = Math.max(0, Math.min(effectiveWidth, clientX - padding));
        const ratio = relativeX / effectiveWidth;

        // 计算页码（1 到 totalPages）
        this.travelerPage = Math.max(1, Math.min(totalPages, Math.round(ratio * (totalPages - 1)) + 1));
    },

    // 穿越模式 - 结束
    endTravelerMode(event) {
        if (!this.travelerMode) return;

        // 如果在取消区域，不跳转
        if (this.travelerInCancelZone) {
            this.cancelTravelerMode();
            return;
        }

        // 跳转到选择的页面
        const targetPage = this.travelerPage;
        this.travelerMode = false;
        document.documentElement.classList.remove('modal-open');

        if (targetPage !== this.getTravelerCurrentPage()) {
            this.goToActivePage(targetPage);
        }
    },

    // 穿越模式 - 取消
    cancelTravelerMode() {
        this.travelerMode = false;
        this.travelerInCancelZone = false;
        document.documentElement.classList.remove('modal-open');
    },

    // 穿越模式：根据当前视图返回总页数
    getTravelerTotalPages() {
        return this.viewMode === 'gallery' ? this.galleryTotalPages : this.totalPages;
    },

    // 穿越模式：根据当前视图返回当前页
    getTravelerCurrentPage() {
        return this.viewMode === 'gallery' ? this.galleryPage : this.currentPage;
    },
};
