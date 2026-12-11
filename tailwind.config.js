/** Tailwind 预编译配置，生成 src/web/res/css/tailwind.css。修改模板或 JS 里的类名后运行 scripts/build_css.py */
module.exports = {
    content: [
        './src/web/index.html',
        './src/web/partials/**/*.html',
        './src/web/res/js/**/*.js',
    ],
};
