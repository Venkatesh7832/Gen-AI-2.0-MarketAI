(function(){
    const SELECT_ID = 'themeSelect';
    const STORAGE_KEY = 'marketai_theme';

    function applyTheme(value){
        const html = document.documentElement;
        if(!value || value === 'system'){
            html.removeAttribute('data-theme');
        } else {
            html.setAttribute('data-theme', value);
        }
    }

    function init(){
        const select = document.getElementById(SELECT_ID);
        if(!select) return;

        // Load saved preference
        const saved = localStorage.getItem(STORAGE_KEY) || 'system';
        select.value = saved;
        applyTheme(saved);

        select.addEventListener('change', function(e){
            const v = e.target.value;
            localStorage.setItem(STORAGE_KEY, v);
            applyTheme(v);
        });

        // Also update if system preference changes and user chose 'system'
        try{
            const mq = window.matchMedia('(prefers-color-scheme: dark)');
            mq.addEventListener && mq.addEventListener('change', function(){
                const curr = localStorage.getItem(STORAGE_KEY) || 'system';
                if(curr === 'system') applyTheme('system');
            });
        }catch(e){}
    }

    if(document.readyState === 'loading'){
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
