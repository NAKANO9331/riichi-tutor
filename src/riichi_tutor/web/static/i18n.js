// 介面翻譯：使用者選了其他語言才載入 translate.js，沒選就不會送出任何文字
(() => {
  const STORAGE_KEY = "riichiTutorLanguage";
  const SOURCE = "chinese_traditional";
  const HTML_LANG = { [SOURCE]: "zh-Hant", english: "en", japanese: "ja" };

  // 麻將術語固定譯法，每行「中文=譯文」，不交給機器翻譯決定
  const GLOSSARY = {
    english: `
      學習模式=Practice
      機器人對戰=Play vs bots
      練習統計=Practice stats
      寶牌指示牌=Dora indicator
      剩餘牌=Tiles left
      立直=Riichi
      副露=Open melds
      牌山=Wall
      牌河=Discards
      進張=Tile acceptance
      向聽=Shanten
      搭子=Partial set
      流局=Exhaustive draw
      和牌=Win
      供託=Riichi sticks
      牌效=Tile efficiency
      一向聽=1-shanten
      現物=Genbutsu
      筋=Suji
      暗槓=Closed kan
      加槓=Added kan
      明槓=Open kan
      開槓=Call kan
      槓=Kan
      何切=What to discard
    `,
    japanese: `
      學習模式=練習モード
      機器人對戰=ボット対戦
      練習統計=練習データ
      寶牌指示牌=ドラ表示牌
      剩餘牌=残り牌
      立直=リーチ
      副露=副露
      牌山=牌山
      牌河=河
      進張=受け入れ
      向聽=向聴
      搭子=ターツ
      流局=流局
      和牌=和了
      供託=供託
      牌效=牌効率
      一向聽=一向聴
      現物=現物
      筋=スジ
      暗槓=暗槓
      加槓=加槓
      明槓=明槓
      開槓=カンする
      槓=カン
      何切=何切る
    `,
  };

  // 牌面靠圖案辨識；帳號與使用者自己打的字不送去翻譯
  const IGNORED_CLASSES = ["tile-face-content", "wall-row", "opponent-hand", "river-grid", "player-rack", "dora-tile", "icon-sprite"];
  const IGNORED_IDS = ["language-select", "account-status", "auth-username", "auth-password", "reason", "reason-text", "dispute-text"];

  const select = document.getElementById("language-select");
  let loading = null;

  const readChoice = () => {
    try { return window.localStorage.getItem(STORAGE_KEY); } catch (error) { return null; }
  };
  const saveChoice = (language) => {
    try { window.localStorage.setItem(STORAGE_KEY, language); } catch (error) { /* 無法保存時只影響下次開啟 */ }
  };

  const configure = (translate) => {
    translate.language.setLocal(SOURCE);
    translate.selectLanguageTag.show = false;
    translate.service.use("client.edge");   // 瀏覽器直接呼叫 Microsoft Edge 翻譯
    translate.request.api.init = "";        // 不檢查套件版本，也不替用不到的翻譯節點測速
    translate.request.speedDetectionControl.checkResponseSpeed = () => {};
    IGNORED_CLASSES.forEach((name) => translate.ignore.class.push(name, null));
    translate.ignore.id.push(...IGNORED_IDS);
    Object.entries(GLOSSARY).forEach(([language, terms]) => translate.nomenclature.append(SOURCE, language, terms));
    translate.listener.start();             // 牌局與解說是動態產生的，之後的變動也要翻
  };

  const load = () => {
    loading ??= new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "/static/vendor/translate.js";
      script.onload = () => { configure(window.translate); resolve(window.translate); };
      script.onerror = () => { script.remove(); loading = null; reject(new Error("translate.js 載入失敗")); };
      document.head.append(script);
    });
    return loading;
  };

  const apply = async (language) => {
    if (language === SOURCE && !loading) return;
    try {
      const translate = await load();
      translate.changeLanguage(language);
      document.documentElement.lang = HTML_LANG[language];
    } catch (error) {
      console.error(error);
      select.value = SOURCE;
    }
  };

  select.addEventListener("change", () => {
    saveChoice(select.value);
    apply(select.value);
  });

  const saved = readChoice();
  if (saved && saved in HTML_LANG) {
    select.value = saved;
    apply(saved);
  }
})();
