// 入口：把各功能模块合并成一个 Alpine 组件
import { t } from './utils.js';
import { createState } from './state.js';
import core from './core.js';
import timeline from './timeline.js';
import tweetDialogs from './tweet_dialogs.js';
import traveler from './traveler.js';
import search from './search.js';
import settings from './settings.js';
import integrity from './integrity.js';
import download from './download.js';
import backup from './backup.js';
import gallery from './gallery.js';
import library from './library.js';
import events from './events.js';
import exporter from './export.js';

// 模板里用到的全局函数
window.t = t;

window.tweetApp = function tweetApp() {
    const app = createState();
    const features = [core, timeline, tweetDialogs, traveler, search, settings, integrity, download,
        backup, gallery, library, events, exporter];
    for (const feature of features) {
        Object.defineProperties(app, Object.getOwnPropertyDescriptors(feature));
    }
    return app;
};
