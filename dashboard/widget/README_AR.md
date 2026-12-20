# ويدجت الآيفون (A70) - خطوات أحمد

قراءة فقط. مفيش أي زرار أوامر، والتوكن بيتحفظ في Keychain على الموبايل بس.

## 1) Cloudflare Zero Trust
1. ادخل one.dash.cloudflare.com ثم Access ثم Service auth ثم Service Tokens ثم Create Service Token.
2. الاسم `smartbot-widget` والمدة سنة. هيظهر Client ID و Client Secret مرة واحدة بس: سيبهم مفتوحين لحد خطوة الموبايل، ومتبعتهمش في أي شات.
3. Access ثم Applications ثم Add an application ثم Self-hosted. الاسم `smartbot-widget`، الدومين `smartbot-dash.pages.dev`، والـ path: `api/widget`.
4. أضف Policy واحدة: الـ Action = **Service Auth**، والـ Include = Service Token = `smartbot-widget`. متضيفش أي policy تانية. احفظ.
5. من صفحة الـ application انسخ **Application Audience (AUD) Tag**.

## 2) Cloudflare Pages
1. Workers & Pages ثم smartbot-dash ثم Settings ثم Variables (Production): أضف `ACCESS_AUD_WIDGET` = الـ AUD اللي نسخته.
2. بعدها لازم deploy للداشبورد (خطوة يدوية بـ wrangler).

## 3) Railway
بعد الـ push: ضيف `STATUS_EXPORT_WIDGET=true` في Variables لسيرفيس البوت. ده اللي بيضيف أرقام الدولار للويدجت. من غيره الويدجت هيقول إن البيانات مقفولة.

## 4) الآيفون
1. نزّل تطبيق **Scriptable** من App Store.
2. افتحه، دوس +، الصق محتوى الملف `dashboard/widget/smartbot.js`، وسمّيه `SmartBot`.
3. شغّله مرة: هيطلب Client ID و Client Secret. الصقهم ودوس Save. المفروض تظهر معاينة الويدجت.
4. الشاشة الرئيسية: ضغطة مطولة ثم + ثم Scriptable، اختار المقاس (صغير / وسط / كبير)، وبعدين دوس على الويدجت واختار Script = SmartBot.
5. شاشة القفل: Customize ثم ضيف ويدجت Scriptable المستطيل واختار SmartBot.

## لو التوكن اتسرب أو الموبايل ضاع
امسح الـ Service Token من Zero Trust: الويدجت هيقف فورًا، وباقي الداشبورد مش متأثر.

ملاحظة: iOS هو اللي بيحدد ميعاد تحديث الويدجت (ممكن يتأخر أكتر من 5 دقايق)، والبيانات نفسها بتتبعت من البوت كل 5 دقايق.
