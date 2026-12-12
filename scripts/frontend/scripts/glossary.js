(function attachGlossary(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.ArmillaryGlossary = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildGlossary() {
  "use strict";

  // 計算頁的「名詞解釋」：一份詞條表與一個抽屜。詞條只解釋名詞，原典的分類照原文寫出並附出處；每個詞第一次在
  // 頁面上出現時照舊就地解釋，抽屜是給讀到後面忘了的人回查的。抽屜不擋住結果（不是對話框），
  // 不送出任何請求，不寫任何儲存；詞條是寫在這支程式裡的靜態字。
  //
  // en：英文對照（宮位制的人名本身就是原文，不另加）。chapter：在結果頁的哪一章看得到。
  const ENTRIES = Object.freeze([
    { key: "asc", term: "上升星座", en: "Ascendant", chapter: "總覽、位置",
      text: "出生那一刻，東方地平線上正在升起的那個星座。要知道準確的出生時間；差幾分鐘就可能換成下一個星座。" },
    { key: "whole_sign", term: "整宮制", en: "Whole Sign", chapter: "宮位與相位",
      text: "把上升星座整個當作第 1 宮，下一個星座是第 2 宮，依此類推，每一宮剛好一個星座。這是最古老的分宮法之一；本站另有幾種分宮法，各種平等提供，不排先後。" },
    { key: "retrograde", term: "逆行", en: "Retrograde", chapter: "位置",
      text: "從地球看，行星有一段時間看起來在星座之間往回走。這是從地球看出去的現象，行星本身沒有倒退。" },
    { key: "node", term: "月交點", en: "Lunar nodes", chapter: "位置",
      text: "月亮的軌道與太陽在天上走的路（黃道）相交的兩點。北交點是月亮由南往北穿過黃道的那一點，南交點在它正對面。" },
    { key: "orb", term: "容許度", en: "Orb", chapter: "宮位與相位",
      text: "兩顆行星的角距離與精確的相位角度相差多少度以內，還算有這個相位。古書給的度數不只一套，本站寫明這次用哪一套。" },
    { key: "aspect", term: "相位", en: "Aspect", chapter: "宮位與相位",
      text: "兩顆行星在黃道上相隔特定的角度：合相 0 度、六分 60 度、刑 90 度、拱 120 度、沖 180 度。原典替相位分了性質：Ptolemy《占星四書》（Tetrabiblos）I.13 說拱與六分是和諧的，刑與沖是不和諧的；al-Bīrūnī《占星術入門》（Kitāb al-Tafhīm）§374 說六分、拱的星座彼此友好，刑不友好，沖是敵對。" },
    { key: "aversion", term: "不合意", en: "Aversion", chapter: "宮位與相位",
      text: "兩個星座之間不成任何一種古典相位：彼此相鄰，或相隔第 6、第 8 個星座。al-Bīrūnī《占星術入門》§374 說與牡羊不相見的是金牛、處女、天蠍、雙魚。" },
    { key: "benefic_malefic", term: "吉星與凶星", en: "Benefic / Malefic", chapter: "古典判斷",
      text: "Ptolemy《占星四書》I.5：古人把木星、金星與月亮歸為吉星，土星（過冷）與火星（過燥）歸為凶星，太陽與水星兩者兼有。其他作者的歸法略有不同，本站照各書原文分別列出。" },
    { key: "sect", term: "日盤／夜盤", en: "Sect", chapter: "古典判斷",
      text: "出生時太陽在地平線上方是日盤，在下方是夜盤。古典技法常依此換用不同的規則，例如命運點的公式、法達的起點。" },
    { key: "domicile_exaltation", term: "廟與旺", en: "Domicile / Exaltation", chapter: "古典判斷",
      text: "古書替每顆行星指定它自己的星座（廟）和它受尊崇的星座（旺）。古書把行星在廟、在旺看作有力，在陷（廟對面的星座）、在弱（旺對面的星座）看作減損；Lilly《Christian Astrology》1647 年版 p.115 的表題就叫 Fortitudes and Debilities（力量與減損）。本站判定廟、旺、陷、弱，都只看整個星座。" },
    { key: "detriment", term: "陷", en: "Detriment", chapter: "古典判斷",
      text: "行星落在自己的廟正對面的星座，例如金星在牡羊（金星的廟是金牛與天秤，天秤的正對面是牡羊）。Lilly《Christian Astrology》1647 年版 p.104 的表有一欄 Detriment，p.105 說金星在牡羊「is said to be in her Detriment」；al-Bīrūnī《占星術入門》§442 稱為 wabāl。Ptolemy《占星四書》沒有陷這一項。本站照原書的分類列出。" },
    { key: "fall", term: "弱", en: "Fall", chapter: "古典判斷",
      text: "行星落在自己的旺正對面的星座，例如土星在牡羊（土星的旺是天秤）。Ptolemy《占星四書》I.19 已有這一項，他稱 depression（降）；Lilly《Christian Astrology》1647 年版 p.104 的表有一欄 Fall，p.105 說土星在牡羊「so is Infortunate」（因而不吉）；al-Bīrūnī《占星術入門》§443 說行星在弱時受到拘束、處境變壞。古書多半另給弱的度數，本站和旺一樣只判整個星座。" },
    { key: "peregrine", term: "外來", en: "Peregrine", chapter: "古典判斷",
      text: "行星所在的度數，在它自己的廟、旺、三分性、界、面五項裡一項都沒有，例如太陽在巨蟹的任何度數。這是 Lilly《Christian Astrology》1647 年版 p.112 的定義，他在 p.115 的表把外來列在減損一邊；al-Bīrūnī《占星術入門》§493 稱為 gharīb，說行星若又在陷或弱，災厄再加上去。外來與接納是兩件事。本站依 Lilly 自己 p.104 那一整張表判定；也有人把 peregrine 譯作游離或浮游。" },
    { key: "bounds_dignity", term: "界", en: "Bounds", chapter: "古典判斷",
      text: "把每個星座切成五段，每段由一顆行星管。古書有好幾套切法，本站平等提供，不替你選。" },
    { key: "face", term: "面／旬", en: "Face / Decan", chapter: "古典判斷",
      text: "把每個星座切成三段，每段 10 度。古書有兩種：一種每段由一顆行星管，一種每段由一個星座管。" },
    { key: "triplicity", term: "三分性", en: "Triplicity", chapter: "古典判斷",
      text: "火、土、風、水四個元素各有幾顆守護行星；日盤與夜盤由不同的行星主事。古書有好幾套，本站平等提供，不替你選。" },
    { key: "lots", term: "命運點與精神點", en: "Lot of Fortune, Lot of Spirit", chapter: "古典判斷",
      text: "用太陽、月亮與上升點的位置算出來的點，不是天體。日盤與夜盤的公式不同。命運點也叫福點、幸運點。這類點統稱阿拉伯點（Lots），也有人稱希臘點；本站一律寫阿拉伯點。除了這兩個，表中還列七個延伸的點：Paulus 第 23 章的五個與 Valens IV.25 的兩個。" },
    { key: "dodecatemoria", term: "十二分部", en: "Dodecatemoria", chapter: "位置",
      text: "把一個點在星座裡走了幾度乘以 12，從同一個星座的起點往後數，數到的位置。Firmicus《Mathesis》II.13 用乘以 12，Manilius《Astronomica》II.693–748 把每個星座分成十二段，落到的星座相同；Paulus《導論》第 22 章另用乘以 13（Paulus 這一條只讀到二手轉述）。" },
    { key: "novenaria", term: "九分部", en: "Novenaria", chapter: "位置（十二分部一區的說明）",
      text: "把每個星座分成九份、每份 3°20′，第一份給同一元素的啟動星座（火象從牡羊、土象從摩羯、風象從天秤、水象從巨蟹起），再依黃道次序往下排，等於把黃經乘以 9。拉丁文稱 novenaria；吠陀占星的 navamsa（D9）是同一條算式，但吠陀用恆星黃道。al-Bīrūnī 與 Abū Maʿshar 都說這是印度的方法。本站不算，只在方法頁說明。" },
    { key: "lunar_mansions", term: "月宿", en: "Lunar mansions", chapter: "古典判斷",
      text: "把月亮繞黃道一圈的路分成 28 段，看月亮落在哪一段。阿拉伯與中世紀歐洲的文獻常用；分法有好幾種。" },
    { key: "planetary_hours", term: "行星時", en: "Planetary hours", chapter: "古典判斷",
      text: "把白天與夜晚各分成 12 段，依固定的順序輪給七顆行星。所以夏天白天的一段比夜晚的一段長。" },
    { key: "time_lords", term: "時間主星", en: "Time lords", chapter: "時間主星",
      text: "把一生切成一段段時期，每段由某顆行星或某個星座輪值的一類古典技法。本站照原典列出輪值表。不替你解盤，也不預測。" },
    { key: "profection", term: "年度小限", en: "Annual profections", chapter: "時間主星",
      text: "（又稱小限法）從上升星座開始，每過一歲往後換一個星座，12 年繞一圈。管那個星座的行星叫年主星。" },
    { key: "monthly_profection", term: "月小限", en: "Monthly profections", chapter: "時間主星",
      text: "把一年再分成 12 個月，從年度小限的星座起每個月換一個星座，往前或往後依星座類型而定。" },
    { key: "firdaria", term: "法達", en: "Firdaria", chapter: "時間主星",
      text: "（又稱法達星限）把一生依古書定好的年數，輪流分給七顆行星和兩個月交點，一輪 75 年；每顆行星的那一大段再分成七小段。" },
    { key: "zodiacal_releasing", term: "黃道釋放", en: "Zodiacal releasing", chapter: "時間主星",
      text: "從命運點或精神點所在的星座起，依各星座的年數往後分期。這個名稱是現代人取的，Valens 本人沒有用這個詞。" },
    { key: "decennials", term: "十年期", en: "Decennials", chapter: "時間主星",
      text: "每段 10 年 9 個分配月，依出生時行星在黃道上的順序輪值；本站算到第二層。" },
    { key: "cazimi", term: "日輪內", en: "Cazimi", chapter: "古典判斷",
      text: "行星幾乎落在太陽正中（阿拉伯文「在太陽之心」）。Lilly《Christian Astrology》1647 年版 p.113 定在離太陽 17 角分以內，"
        + "al-Bīrūnī《占星術入門》§481–484 定在不到 16 角分（1 角分是 1 度的 60 分之 1）。"
        + "Lilly 說各家都認為行星在日輪內因而得力。" }, { key: "combust", term: "焦傷", en: "Combust", chapter: "古典判斷",
      text: "行星離太陽很近，被太陽的光燒到（阿拉伯文 muḥtariq、拉丁文 combustus，字面是「被燒」）。"
        + "界線各家不同：Lilly《Christian Astrology》1647 年版 p.113 是 8°30′ 以內，al-Bīrūnī《占星術入門》§481–484 大多是 6° 以內。"
        + "Lilly 說任何行星的焦傷「是所能有的最大不幸」（p.111）；al-Bīrūnī 說行星的作用在焦傷時最小（§486）。" },
    { key: "under_beams", term: "在光束下", en: "Under the beams", chapter: "古典判斷",
      text: "比焦傷再遠一點，古典上描述行星被太陽的光芒遮蔽；本站依固定角距分類，不做可見性模型。Lilly《Christian Astrology》1647 年版 p.113 到 17° 為止；"
        + "希臘化時期的作者只用一條 15° 的線。al-Bīrūnī《占星術入門》§481 說行星在光束下「像被關住的囚犯」。" },
    { key: "swift_slow", term: "行速快慢", en: "Swift or slow in motion", chapter: "古典判斷",
      text: "行星這一天在黃道上走的度數，比它的「平均每日行度」（mean motion）多是行速快，少是行速慢。"
        + "Lilly《Christian Astrology》1647 年版 p.168 這樣定義，各行星章給了平均，例如土星每天 2′01″、月亮 13°10′36″；"
        + "逆行的行星比的是每天退的度數（p.178 的例子）。p.115 把行速快列為偶然強，行速慢列為偶然弱。" },
    { key: "stationary", term: "停滯", en: "Stationary", chapter: "古典判斷",
      text: "行星看起來幾乎停住不動：快要由順行轉成逆行是第一次停滯，由逆行轉回順行是第二次停滯。"
        + "Lilly《Christian Astrology》1647 年版寫各行星在轉向前停幾天：土星 5 天、木星 5 天與 4 天、火星兩三天與 2 天、"
        + "金星 2 天、水星 1 天；轉向之後只替火星另寫了一天（轉回順行之後）。太陽與月亮不會停滯。" },
    { key: "oriental_occidental", term: "東出西入", en: "Oriental and occidental", chapter: "古典判斷",
      text: "相對太陽的位置。東出（oriental）的行星比太陽早升起，清晨在東方天空看得到，所以又叫晨星；"
        + "在黃道上它其實位於太陽的西側。西入（occidental）的行星在太陽下山後還留在西方天空，叫昏星，在黃道上位於太陽東側。"
        + "Lilly《Christian Astrology》1647 年版 p.114 這樣定義；月亮從滿月到新月是東出。古書另有以天空四象限分東西的用法，本站不輸出。" },
    { key: "void_of_course", term: "月空亡", en: "Void of course", chapter: "古典判斷",
      text: "月亮離開它所在的星座之前，不再與任何行星入相。Lilly《Christian Astrology》1647 年版 p.112 有這一條，"
        + "並說在卜卦（就一個問題起盤）裡，月空亡時事情很少順利進展。本站另要求相位在換星座前精確完成；"
        + "這兩個條件合起來是誰定的，至今沒有定論，所以名稱不掛古人，見方法頁〈月空亡〉一節。" },
    { key: "joys", term: "喜樂宮", en: "Joys", chapter: "古典判斷",
      text: "古書說每顆行星在某一宮特別「喜樂」：水星第 1 宮、月亮第 3 宮、金星第 5 宮、火星第 6 宮、太陽第 9 宮、"
        + "木星第 11 宮、土星第 12 宮。這一組通常引 Paulus《導論》（Eisagōgika）第 24 章，本站只讀到轉引；"
        + "Firmicus《Mathesis》卷二第 19 章另說第 8 宮只有月亮喜樂，而且只在夜盤。兩條都列。" },
    { key: "hayz", term: "hayz 與 halb", en: "Hayz / Halb", chapter: "古典判斷",
      text: "中世紀阿拉伯語占星書的用詞，沒有通行的中文譯名，照原文寫。說的是一顆行星的所在合不合乎它屬於白天或夜晚一組。"
        + "al-Bīrūnī《占星術入門》第 496 節：白天一組的行星白天在地平上、夜裡在地平下（夜晚一組相反）叫 halb；"
        + "再加上陽性行星在陽性星座、陰性行星在陰性星座，叫 hayyiz。Lilly《Christian Astrology》1647 年版 p.113 只有 hayz，"
        + "對夜晚一組該在地平上或下，說法與 al-Bīrūnī 相反；本站兩種都列。" },
    { key: "house_triad", term: "始宮／續宮／果宮", en: "Angular / Succedent / Cadent", chapter: "古典判斷",
      text: "第 1、4、7、10 宮是始宮（又稱角宮），各自的下一宮是續宮，再下一宮是果宮。"
        + "Ptolemy《占星四書》卷三第 3、10 章把果宮稱為「自始宮下落」的宮。" },
    { key: "prenatal_syzygy", term: "產前朔望", en: "Prenatal syzygy", chapter: "位置",
      text: "出生前最近的一次朔或望。朔是新月，太陽和月亮在黃道上同一個度數；望是滿月，兩者正好相對。"
        + "Ptolemy《占星四書》卷三第 2 章用它的度數來推定出生的上升度數。本站只列時刻與度數，不替你改上升點。" },
    { key: "fixed_stars", term: "恆星", en: "Fixed stars", chapter: "位置",
      text: "天上彼此位置幾乎不變的星，相對於在黃道上移動的行星而言。Ptolemy《占星四書》卷一第 9 章用行星來說明亮星的性質，"
        + "例如畢宿五（Aldebaran）性質如火星。本站只列位置與星等，不判定行星與恆星的合相。" },
    { key: "antiscia", term: "反照點", en: "Antiscia", chapter: "位置",
      text: "把一個點對 0° 巨蟹—0° 摩羯這條軸鏡射得到的位置；對 0° 牡羊—0° 天秤鏡射的叫反向反照點（contra-antiscia）。"
        + "見於 Firmicus《Mathesis》卷二第 29 章與 Lilly《Christian Astrology》1647 年版 pp.90–92。本站只列位置，不做判定。" },
    { key: "tropical", term: "回歸黃道", en: "Tropical zodiac", chapter: "計算口徑",
      text: "以春分點（太陽每年由南往北穿過天球赤道的那一點）為牡羊 0°，把黃道等分成十二個星座。星座跟著季節走，不跟著背景的星星走。本站預設用回歸黃道。" },
    { key: "sidereal", term: "恆星黃道", en: "Sidereal zodiac", chapter: "計算口徑",
      text: "以背景恆星為準定出牡羊 0°，星座跟著星星走。因為歲差，現在恆星黃道的起點和回歸黃道相差二十多度；差多少要選一種歲差校正（ayanamsa），各家定法不同。" },
    { key: "precession", term: "歲差", en: "Precession", chapter: "計算口徑",
      text: "地球自轉軸像陀螺一樣緩慢擺動，使春分點沿黃道往回移，大約每 72 年 1 度、約兩萬六千年一圈。回歸黃道與恆星黃道的差距就是這樣累積出來的。" },
    { key: "placidus", term: "Placidus", chapter: "宮位與相位",
      text: "四分宮制的一種：以上升點、中天為四個角，再依天體從地平升到中天（或從中天落到地平）所花時間的三等分切出其餘的宮。以 17 世紀的 Placidus de Titis 命名。高緯度地區有些度數算不出來。" },
    { key: "regiomontanus", term: "Regiomontanus", chapter: "宮位與相位",
      text: "四分宮制的一種：把天球赤道從東方地平起每 30 度等分，再經由南北兩點投影到黃道上定出各宮。以 15 世紀的 Regiomontanus 命名。" },
    { key: "alcabitius", term: "Alcabitius", chapter: "宮位與相位",
      text: "四分宮制的一種：把上升點所在度數的晝弧與夜弧（在地平上方與下方走的時間）各三等分來切宮。以 10 世紀的 al-Qabīṣī 命名，中世紀阿拉伯與拉丁文獻常用。" },
    { key: "porphyry", term: "Porphyry", chapter: "宮位與相位",
      text: "四分宮制的一種：以上升點、中天為四個角，把每兩個角之間的黃道度數直接三等分。以 3 世紀的 Porphyry 命名，是最簡單的四分宮制。" },
    { key: "equal_house", term: "等分宮制", en: "Equal house", chapter: "宮位與相位",
      text: "從上升點的度數起，每 30 度一宮。和整宮制一樣每宮 30 度，差在起點是上升點的度數，不是上升星座的 0°；中天不一定落在第 10 宮的起點。" },
    { key: "campanus", term: "Campanus", chapter: "宮位與相位",
      text: "四分宮制的一種：把天頂、東方、天底、西方連成的大圓（卯酉圈）每 30 度等分，再投影到黃道上定出各宮。以 13 世紀的 Campanus of Novara 命名。" },
    { key: "iana_timezone", term: "IANA 時區名稱", en: "IANA time zone", chapter: "收據與匯出",
      text: "國際通用的時區資料庫裡每個時區的名字，寫成「洲/城市」，例如 Asia/Taipei（臺灣時間）。名字裡的城市只是代表；同一個名字涵蓋整個使用同一套鐘點歷史的地區。資料庫記下各地歷年的標準時與夏令時間，計算服務用它把出生的鐘面時間換成世界時。" },
    { key: "representative_instant", term: "代表性時刻", en: "Representative instant", chapter: "總覽、收據與匯出",
      text: "只知道日期時，計算時拿來代表這一天的一個時刻，用來算出一張可以看的盤。它不是出生時刻；在這一天裡會變動的位置（例如月亮的度數），不要當成出生那一刻的位置。" },
    { key: "receipt", term: "收據", en: "Receipt", chapter: "收據與匯出",
      text: "這次計算用了哪個時區、哪一版程式與哪種算法的紀錄，讓別人可以照著重算核對。" },
  ]);

  /** 底部抽屜的斷點：與 calculate.css 的 @media (max-width:640px) 相同。 */
  const NARROW_SHEET_QUERY = "(max-width: 640px)";

  const BY_KEY = new Map(ENTRIES.map((entry) => [entry.key, entry]));

  const TEXT = Object.freeze({ title: "名詞解釋", close: "關閉名詞解釋", lead: "只解釋名詞；不替這張盤做個人解讀。", where: "在：" });

  /**
   * 頁面上的抽屜：第一次呼叫時建出並接線。openers 是「名詞解釋」鈕的選擇器；頁面上帶 data-term 的詞（.term）點了就打開
   * 抽屜並捲到那一條。焦點：打開時交給抽屜的標題（或那一條詞），Esc 或「關閉」收起並把焦點還給打開它的元素。
   */
  function mount(doc, { host, openers = "[data-glossary-open]" } = {}) {
    const win = doc.defaultView;
    const node = (tag, className, text) => {
      const element = doc.createElement(tag);
      if (className) element.className = className;
      if (text !== undefined) element.textContent = text;
      return element;
    };
    // div 而不是 aside：窄螢幕上它是 dialog，而 aside 不能掛 dialog 的角色；寬螢幕是側欄，標成 complementary。
    const drawer = node("div", "glossary");
    drawer.id = "glossary";
    drawer.setAttribute("role", "complementary");
    drawer.setAttribute("aria-labelledby", "glossary-title");
    drawer.hidden = true;
    const head = node("div", "glossary-head");
    const title = node("h2", null, TEXT.title);
    title.id = "glossary-title";
    title.tabIndex = -1;
    const close = node("button", "ghost small glossary-close", "關閉");
    close.type = "button";
    close.setAttribute("aria-label", TEXT.close);
    head.append(title, close);
    const lead = node("p", "note glossary-lead", TEXT.lead);
    const list = node("dl", "glossary-list");
    ENTRIES.forEach((entry) => {
      const term = node("dt", null, entry.term);
      term.id = `glossary-${entry.key}`;
      term.tabIndex = -1;
      if (entry.en) { const en = node("span", "en", entry.en); en.lang = "en"; term.append(" ", en); }
      const text = node("dd", null, entry.text);
      text.appendChild(node("span", "glossary-where", `${TEXT.where}${entry.chapter}`));
      list.append(term, text);
    });
    drawer.append(head, lead, list);
    (host || doc.body).appendChild(drawer);
    // 窄螢幕（與 calculate.css 的底部抽屜同一個斷點）上，抽屜蓋住大半個畫面，實際上是模態：
    // 打開時標成 dialog／aria-modal，並把抽屜以外的頁面設為 inert，Tab 不會跑到被蓋住的連結；
    // 關閉時還原成側欄（complementary）。寬螢幕是側欄，維持非模態。
    let inerted = [];
    const narrow = () => Boolean(win && typeof win.matchMedia === "function" && win.matchMedia(NARROW_SHEET_QUERY).matches);
    function makeModal() {
      drawer.setAttribute("role", "dialog");
      drawer.setAttribute("aria-modal", "true");
      for (let item = drawer; item.parentElement && item !== doc.body; item = item.parentElement) {
        [...item.parentElement.children].forEach((sibling) => {
          if (sibling === item || sibling.hasAttribute("inert") || sibling.tagName === "SCRIPT") return;
          sibling.setAttribute("inert", "");
          inerted.push(sibling);
        });
      }
    }
    function releaseModal() {
      inerted.forEach((item) => item.removeAttribute("inert"));
      inerted = [];
      drawer.setAttribute("role", "complementary");
      drawer.removeAttribute("aria-modal");
    }
    let opener = null;
    function open(key, from) {
      opener = from || null;
      drawer.hidden = false;
      releaseModal();
      if (narrow()) makeModal();
      drawer.querySelectorAll("dt.is-hit").forEach((item) => item.classList.remove("is-hit"));
      const hit = key && BY_KEY.has(key) ? drawer.querySelector(`#glossary-${key}`) : null;
      if (hit) {
        hit.classList.add("is-hit");
        if (typeof hit.scrollIntoView === "function") hit.scrollIntoView({ block: "start" });
        hit.focus({ preventScroll: true });
      } else { list.scrollTop = 0; title.focus({ preventScroll: true }); }
      doc.querySelectorAll(openers).forEach((button) => button.setAttribute("aria-expanded", "true"));
    }
    function shut() {
      if (drawer.hidden) return;
      drawer.hidden = true;
      releaseModal();
      doc.querySelectorAll(openers).forEach((button) => button.setAttribute("aria-expanded", "false"));
      if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus();
      opener = null;
    }
    doc.querySelectorAll(openers).forEach((button) => {
      button.setAttribute("aria-controls", "glossary");
      button.setAttribute("aria-expanded", "false");
    });
    doc.addEventListener("click", (event) => {
      const target = event.target && event.target.closest ? event.target : null;
      if (!target) return;
      const term = target.closest(".term[data-term]");
      if (term) { event.preventDefault(); open(term.dataset.term, term); return; }
      const button = target.closest(openers);
      if (button) { if (drawer.hidden) open(null, button); else shut(); }
    });
    close.addEventListener("click", shut);
    // Esc 只關最上層：抽屜開著時先關抽屜，並標記 defaultPrevented，星盤的點選標示不跟著清除。
    doc.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || event.defaultPrevented || drawer.hidden) return;
      if (event.target && event.target.closest && event.target.closest("dialog")) return;
      event.preventDefault();
      shut();
    }, true);
    // 旋轉或縮放跨過斷點時，開著的抽屜跟著換成模態或側欄。
    if (win) win.addEventListener("resize", () => {
      if (drawer.hidden || narrow() === (drawer.getAttribute("aria-modal") === "true")) return;
      releaseModal();
      if (narrow()) {
        makeModal();
        if (!drawer.contains(doc.activeElement)) title.focus({ preventScroll: true });
      }
    });
    if (win) win.addEventListener("pagehide", () => { drawer.hidden = true; releaseModal(); });
    return Object.freeze({ open, close: shut, element: drawer });
  }

  return Object.freeze({ ENTRIES, TEXT, mount });
});
