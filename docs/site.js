"use strict";
// What the pages of the website share: the languages and the bar.

// Languages: the store's, each in its own name. A catalog, lang/<code>.json, maps a text's English (an element's
// HTML, spaces made single) to its translation; what it lacks stays English. The choice is kept; else the browser's.
const LANGUAGES = [["en", "English"], ["es", "Español"], ["pt", "Português (Brasil)"], ["fr", "Français"],
  ["it", "Italiano"], ["nl", "Nederlands"], ["tr", "Türkçe"], ["vi", "Tiếng Việt"], ["ru", "Русский"], ["ar", "العربية"], ["zh", "简体中文"], ["zh-Hant", "繁體中文"], ["ja", "日本語"]];
let L = {};
const onLanguage = [];     // what else a page draws again in the language
const t = (text) => L[text] || text;
const plain = (html) => html.replace(/\s+/g, " ").trim();
const texts = [...document.querySelectorAll("[data-t]")].map((el) => [el, el.innerHTML]);
const attrs = [...document.querySelectorAll("[data-ta]")].map((el) => [el, el.dataset.ta, el.getAttribute(el.dataset.ta)]);
const TITLE = document.title;
// Chinese written in Taiwan, Hong Kong and Macau, or marked Hant, is Traditional (issue 42).
function languageOf(list) {
  for (const tag of list) {
    const low = String(tag).toLowerCase().replace(/_/g, "-");
    if (/^zh-(hant|tw|hk|mo)(-|$)/.test(low)) return "zh-Hant";
    const code = low.split("-")[0];
    if (LANGUAGES.some(([c]) => c === code)) return code;
  }
  return "en";
}
async function useLanguage(code) {
  let catalog = {};
  if (code !== "en") {
    try { catalog = await (await fetch("lang/" + code + ".json")).json(); } catch (e) { code = "en"; }
  }
  L = catalog;
  texts.forEach(([el, en]) => { el.innerHTML = L[plain(en)] || en; });
  attrs.forEach(([el, name, en]) => el.setAttribute(name, t(en)));
  document.title = t(TITLE);
  const root = document.documentElement;
  root.lang = code === "zh" ? "zh-Hans" : code === "pt" ? "pt-BR" : code;
  root.dir = code === "ar" ? "rtl" : "ltr";
  langSelect.value = code;
  document.getElementById("langname").textContent = LANGUAGES.find(([c]) => c === code)[1];
  onLanguage.forEach((f) => f());
  fitMenu();
}
const langSelect = document.getElementById("lang");
langSelect.innerHTML = LANGUAGES.map(([c, name]) => `<option value="${c}">${name}</option>`).join("");
langSelect.addEventListener("change", () => {
  try { localStorage.setItem("lang", langSelect.value); } catch (e) {}
  useLanguage(langSelect.value);
});

// The bar's line shows once the page scrolls.
const bar = document.getElementById("bar");
const menuButton = document.getElementById("menuButton");
const moreLinks = document.getElementById("moreLinks");
function closeMenu() { menuButton.setAttribute("aria-expanded", "false"); }
function fitMenu() {
  closeMenu();
  bar.classList.remove("compact", "small", "iconOnly");
  const wrap = bar.querySelector(".wrap");
  const tight = () => {
    const style = getComputedStyle(wrap);
    return bar.querySelector(".brand").offsetWidth + bar.querySelector("nav").offsetWidth +
      parseFloat(style.columnGap) + parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) > wrap.clientWidth;
  };
  if (tight()) bar.classList.add("compact");
  if (tight()) bar.classList.add("small");
  if (tight()) bar.classList.add("iconOnly");
}
menuButton.addEventListener("click", () => menuButton.setAttribute("aria-expanded",
  String(menuButton.getAttribute("aria-expanded") !== "true")));
function dismissMenu(event) { if (!menuButton.contains(event.target)) closeMenu(); }
document.addEventListener("click", dismissMenu);
document.addEventListener("focusin", event => {
  if (!moreLinks.contains(event.target)) dismissMenu(event);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && menuButton.getAttribute("aria-expanded") === "true") {
    closeMenu();
    menuButton.focus();
  }
});
addEventListener("resize", fitMenu);
fitMenu();
addEventListener("scroll", () => bar.classList.toggle("scrolled", scrollY > 4), { passive: true });

/** The language chosen before, else the browser's: called once a page's own script is ready. */
function startLanguage() {
  let wanted = "";
  try { wanted = localStorage.getItem("lang") || ""; } catch (e) {}
  useLanguage(LANGUAGES.some(([c]) => c === wanted) ? wanted : languageOf(navigator.languages || [navigator.language]));
}
