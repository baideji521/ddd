// America/Los_Angeles 硬固定：document_start MAIN world 注入，每页每帧自动生效，不靠 CDP 临时套。
(() => {
  Object.defineProperty(window, "__TZ_LA_FIXED__", { value: (window.__TZ_LANG_CONFIG__||{}).timezone || "America/Los_Angeles" });
  const CFG = window.__TZ_LANG_CONFIG__ || {};
  const TZ = CFG.timezone || "America/Los_Angeles";
  const LANG = CFG.language || "en-US";
  // 语言硬固定 en-US：navigator.language/languages
  try {
    Object.defineProperty(navigator, "language", { get: () => LANG, configurable: true });
    Object.defineProperty(navigator, "languages", { get: () => Object.freeze([...new Set([LANG, LANG.split("-")[0]])]), configurable: true });
  } catch {}
  // Intl 各构造器默认 locale 改 en-US（显式传了 locale 的不改）
  for (const name of ["NumberFormat", "Collator", "PluralRules", "RelativeTimeFormat", "ListFormat", "DisplayNames", "Segmenter"]) {
    const Native = Intl[name];
    if (typeof Native !== "function") continue;
    function Wrapped(locales, options) {
      const loc = locales === undefined ? LANG : locales;
      if (!new.target) return new Native(loc, options);
      return Reflect.construct(Native, [loc, options], new.target);
    }
    Wrapped.prototype = Native.prototype;
    if (Native.supportedLocalesOf) Wrapped.supportedLocalesOf = Native.supportedLocalesOf.bind(Native);
    try { Object.defineProperty(Intl, name, { value: Wrapped, writable: true, configurable: true }); } catch {}
  }
  const NativeDTF = Intl.DateTimeFormat;
  const nativeResolved = NativeDTF.prototype.resolvedOptions;

  function withTZ(options) {
    const o = Object.assign({}, options || {});
    if (!o.timeZone) o.timeZone = TZ;
    return o;
  }
  function DateTimeFormat(locales, options) {
    const loc = locales === undefined ? LANG : locales;
    if (!new.target) return new NativeDTF(loc, withTZ(options));
    return Reflect.construct(NativeDTF, [loc, withTZ(options)], new.target);
  }
  DateTimeFormat.prototype = NativeDTF.prototype;
  DateTimeFormat.supportedLocalesOf = NativeDTF.supportedLocalesOf.bind(NativeDTF);
  Object.defineProperty(Intl, "DateTimeFormat", { value: DateTimeFormat, writable: true, configurable: true });

  // LA 墙钟部件（用原生构造器，避免递归）
  const partsFmt = new NativeDTF(LANG, {
    timeZone: TZ, hourCycle: "h23", weekday: "short",
    year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
  const WD = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
  function laParts(date) {
    const p = {};
    for (const part of partsFmt.formatToParts(date)) p[part.type] = part.value;
    return {
      year: +p.year, month: +p.month - 1, date: +p.day, day: WD[p.weekday],
      hours: (+p.hour) % 24, minutes: +p.minute, seconds: +p.second,
      ms: date.getUTCMilliseconds(),
    };
  }
  function offsetMinutes(date) {
    // LA 墙钟当作 UTC 与真实 UTC 之差 = LA 的 UTC 偏移（PST -480 / PDT -420）
    const p = laParts(date);
    const asUTC = Date.UTC(p.year, p.month, p.date, p.hours, p.minutes, p.seconds);
    return Math.round((asUTC - Math.floor(date.getTime() / 1000) * 1000) / 60000);
  }

  const DP = Date.prototype;
  const def = (name, fn) => Object.defineProperty(DP, name, { value: fn, writable: true, configurable: true });
  def("getTimezoneOffset", function () { return -offsetMinutes(this); });
  def("getFullYear", function () { return laParts(this).year; });
  def("getMonth", function () { return laParts(this).month; });
  def("getDate", function () { return laParts(this).date; });
  def("getDay", function () { return laParts(this).day; });
  def("getHours", function () { return laParts(this).hours; });
  def("getMinutes", function () { return laParts(this).minutes; });
  def("getSeconds", function () { return laParts(this).seconds; });
  // getMilliseconds 与时区无关，原生保留

  const origToLocaleString = DP.toLocaleString;
  const origToLocaleDateString = DP.toLocaleDateString;
  const origToLocaleTimeString = DP.toLocaleTimeString;
  def("toLocaleString", function (locales, options) { return origToLocaleString.call(this, locales === undefined ? LANG : locales, withTZ(options)); });
  def("toLocaleDateString", function (locales, options) { return origToLocaleDateString.call(this, locales === undefined ? LANG : locales, withTZ(options)); });
  def("toLocaleTimeString", function (locales, options) { return origToLocaleTimeString.call(this, locales === undefined ? LANG : locales, withTZ(options)); });

  const origNumToLocale = Number.prototype.toLocaleString;
  Object.defineProperty(Number.prototype, "toLocaleString", {
    value: function (locales, options) { return origNumToLocale.call(this, locales === undefined ? LANG : locales, options); },
    writable: true, configurable: true,
  });

  const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const pad = (n, w = 2) => String(n).padStart(w, "0");
  function tzName(date) {
    const off = offsetMinutes(date);
    const sign = off < 0 ? "-" : "+";
    const abs = Math.abs(off);
    let abbr = TZ; try { abbr = new NativeDTF("en-US",{timeZone:TZ,timeZoneName:"long"}).formatToParts(date).find(x=>x.type==="timeZoneName")?.value || TZ; } catch {}
    return `GMT${sign}${pad(Math.floor(abs / 60))}${pad(abs % 60)} (${abbr})`;
  }
  def("toString", function () {
    if (isNaN(this.getTime())) return "Invalid Date";
    const p = laParts(this);
    return `${DAYS[p.day]} ${MONTHS[p.month]} ${pad(p.date)} ${p.year} ${pad(p.hours)}:${pad(p.minutes)}:${pad(p.seconds)} ${tzName(this)}`;
  });
  def("toDateString", function () {
    if (isNaN(this.getTime())) return "Invalid Date";
    const p = laParts(this);
    return `${DAYS[p.day]} ${MONTHS[p.month]} ${pad(p.date)} ${p.year}`;
  });
  def("toTimeString", function () {
    if (isNaN(this.getTime())) return "Invalid Date";
    const p = laParts(this);
    return `${pad(p.hours)}:${pad(p.minutes)}:${pad(p.seconds)} ${tzName(this)}`;
  });

  function tzWorkerMain() {
    const CFG = self.__TZ_LANG_CONFIG__ || {}; const TZ = CFG.timezone || "America/Los_Angeles"; const LANG = CFG.language || "en-US";
    try { Object.defineProperty(navigator, "language", { get: () => LANG, configurable: true });
      Object.defineProperty(navigator, "languages", { get: () => Object.freeze([LANG, LANG.split("-")[0]]), configurable: true }); } catch {}
    const NDTF = Intl.DateTimeFormat;
    function DTF(locales, options) { const o = Object.assign({}, options || {}); if (!o.timeZone) o.timeZone = TZ;
      const loc = locales === undefined ? LANG : locales;
      return new.target ? Reflect.construct(NDTF, [loc, o], new.target) : new NDTF(loc, o); }
    DTF.prototype = NDTF.prototype; DTF.supportedLocalesOf = NDTF.supportedLocalesOf.bind(NDTF);
    try { Object.defineProperty(Intl, "DateTimeFormat", { value: DTF, writable: true, configurable: true }); } catch {}
    const fmt = new NDTF(LANG, { timeZone: TZ, hourCycle: "h23", year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit" });
    Date.prototype.getTimezoneOffset = function () { const p={}; for (const x of fmt.formatToParts(this)) p[x.type]=x.value;
      const asUTC = Date.UTC(+p.year, +p.month-1, +p.day, (+p.hour)%24, +p.minute, +p.second);
      return -Math.round((asUTC - Math.floor(this.getTime()/1000)*1000)/60000); };
  }

  // Worker 漏点：dedicated Worker 里 Intl/Date 默认走系统时区，包装 Worker 注入同款固定
  try {
    const NativeWorker = window.Worker;
    if (NativeWorker && !NativeWorker.__tzWrapped) {
      function WrappedWorker(url, options) {
        try {
          if (options && options.type === "module") return new NativeWorker(url, options);
          const abs = new URL(url, location.href).href;
          const code = "self.__TZ_LANG_CONFIG__=" + JSON.stringify({timezone:TZ,language:LANG}) + ";\n" +
            "(" + tzWorkerMain.toString() + ")();\nimportScripts(" + JSON.stringify(abs) + ");";
          return new NativeWorker(URL.createObjectURL(new Blob([code], {type:"text/javascript"})), options);
        } catch { return new NativeWorker(url, options); }
      }
      WrappedWorker.prototype = NativeWorker.prototype;
      WrappedWorker.__tzWrapped = true;
      Object.defineProperty(window, "Worker", { value: WrappedWorker, writable: true, configurable: true });
    }
  } catch {}
})();
