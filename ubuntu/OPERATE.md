# أوامر التشغيل والاختبارات السريعة

الشرح الكامل في [README.md](README.md). انسخ الأمر فقط، بدون كتابة `mininet>`.

## 1. الكنترولر — ترمينال1

شغّله مرة واحدة واتركه مفتوحًا:

```bash
SDN_ROUTING_MODE=balanced SDN_POLL_INTERVAL=5 SDN_LINK_CAPACITY_MBPS=100 SDN_CONGESTION_PERCENT=70 bash ~/sdn-project/run.sh controller 2>&1 | tee -a /tmp/sdn-controller-demo.log | grep --line-buffered -v 'C4 BANDWIDTH'
```

## 2. Grid والداشبورد

**ترمينال2 — Ubuntu:**

```bash
bash ~/sdn-project/run.sh network grid
```

**ترمينال3 — Ubuntu:**

```bash
bash ~/sdn-project/run.sh dashboard
```

**المتصفح:** افتح الرابط واختارH1→H6.

```text
http://127.0.0.1:8081
```

الداشبورد المعتمدة تعرض المسار بأسهم اتجاهية، واستهلاك الوصلات، وحالة Congestion وElephant Flows. ملفاتها داخل `dashboard/`، ويشغّلها الأمر أعلاه على بورت `8081`. بعد التحديث استخدم `Ctrl+Shift+R` في المتصفح. النسخة التجريبية أصبحت نفس الداشبورد المعتمدة؛ التشغيل على `8082` لم يعد مستخدمًا.

## 3. الجاهزية والاتصال

**ترمينال4 — Ubuntu:** انتظر6سويتشات و7وصلات و`discovery_ready: true`.

```bash
curl -sS --max-time 3 http://127.0.0.1:8080/sdn/status | python3 -m json.tool
```

**عند `mininet>`:** المطلوب30/30.

```text
pingall
```

**عند `mininet>` — جدولS1:**

```text
sh ovs-ofctl -O OpenFlow13 dump-flows s1
```

## 4. الموازنة والتعافي — Grid فقط

**عند `mininet>` — حمل85+30Mbps لمدة60ثانية:** انتظر انتهائه.

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/grid_demo.py', init_globals=dict(h1=h1,h3=h3,h5=h5,h6=h6)) and None
```

راجع انتقالH1→H6 إلى `[1,4,5,6]` بأولوية21أو أعلى.

**عند `mininet>` — التعافي الاختياري:** بعد نجاح النقل؛ يفصلS5–S6 ثم يعيدها.

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/link_failure_demo.py', init_globals=dict(net=net)) and None
```

**بديل التعافيH2→H6:** اختار هذا الزوج في الداشبورد؛ يقطعS5–S6 أيضًا.

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/link_failure_demo.py')['run_link_failure_demo'](net, source_name='h2', presentation=True)
```

**القطع اليدوي اختياري، بدون تشغيل سكربت التعافي بالتزامن:**

```text
link s5 s6 down
```

أعد الوصلة قبل أي تجربة أخرى:

```text
link s5 s6 up
```

## 5. Fat-tree بنفس الكنترولر

**عند `mininet>`:** بعد انتهاء التجربة الحالية، أغلق الشبكة فقط.

```text
exit
```

**ترمينال4:** انتظر `switches: 0` و`links: 0` و`hosts: 0`.

```bash
curl -sS --max-time 3 http://127.0.0.1:8080/sdn/status | python3 -m json.tool
```

**ترمينال2 — Ubuntu:** اترك الكنترولر والداشبورد شغّالين.

```bash
bash ~/sdn-project/run.sh network fattree
```

**ترمينال4:** انتظر20سويتشًا و32وصلة و`discovery_ready: true`.

```bash
curl -sS --max-time 3 http://127.0.0.1:8080/sdn/status | python3 -m json.tool
```

**عند `mininet>`:** المطلوب240/240. اختارH1→H16 في الداشبورد.

```text
pingall 2
```

**ترمينال4 — رقم الكنترولر:** قارنه قبل وبعد التبديل.

```bash
pgrep -af '[o]sken-manager'
```

للرجوع إلىGrid: اكتب`exit`، وانتظر0/0/0، ثم شغّل أمر`network grid` من الخطوة2.

## 6. معايرة iperf3 — عند الحاجة

**اختار جولة واحدة أو خمسًا؛ الواحدة بديل سريع وليست شرطًا قبل الخمس.** نفّذ بعد نجاح الاتصال وظهور قراءاتC4، على الشبكة المفتوحة حاليًا.

**Fat-tree — جولة واحدة، عند `mininet>`:**

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/bandwidth_accuracy.py')['run'](net, target_name='h16', runs=1) and None
```

**Fat-tree — أو خمس جولات:**

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/bandwidth_accuracy.py')['run'](net, target_name='h16', runs=5) and None
```

**Grid — جولة واحدة، عند `mininet>` إذا كانتGrid هي المفتوحة:**

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/bandwidth_accuracy.py')['run'](net, target_name='h6', runs=1) and None
```

**Grid — أو خمس جولات:**

```text
py __import__('runpy').run_path('/home/fouad/sdn-project/experiments/bandwidth_accuracy.py')['run'](net, target_name='h6', runs=5) and None
```

كل جولة30ثانية/5Mbps. النتائج في `experiments/results`؛ راجع اكتمال الجولات وخطأ<10%. عند توقف القياس، احتفظ بالJSON والسجل قبل تكراره.

### iperf3 يدوي على Fat-tree — اختياري

**عند `mininet>` — السيرفر:**

```text
h16 iperf3 -s -1 -p 5201 > /tmp/sdn-manual-fattree-iperf3.log 2>&1 &
```

**تحقق منLISTEN:**

```text
h16 ss -ltn 'sport = :5201'
```

**العميل بعد جاهزية السيرفر:**

```text
h1 iperf3 -c 10.0.0.16 -p 5201 -u -b 5M -l 1400 -t 30 -i 1
```

**خرج السيرفر:**

```text
h16 cat /tmp/sdn-manual-fattree-iperf3.log
```

علىGrid استخدمh6 و10.0.0.6 بدلh16 و10.0.0.16. السيرفر ينتهي بعد جلسة واحدة. الإرسال اليدوي لا يحسب خطأC4 ولا يلزم قبل المعايرة.

## 7. الإغلاق

**عند `mininet>`:**

```text
exit
```

ثم `Ctrl+C` في ترمينال الكنترولر والداشبورد.

**تنظيف اختياري فقط لو بقيت آثار بعد خروجMininet — Ubuntu عادي:**

```bash
sudo mn -c
```

## التشخيص والاختبارات الآلية — منفصلة عن العرض

أغلق الشبكة والكنترولر اليدويين قبل فحوص الشبكة الآلية؛ تبدأ كنترولرها وشبكاتها بنفسها.

**Ubuntu — تحققGrid→Fat-tree بنفس الكنترولر:**

```bash
sudo python3 ~/sdn-project/experiments/check_mininet_lifecycle.py --topologies grid fattree
```

**Ubuntu — تشخيصiperf3 بجولة واحدة:**

```bash
sudo python3 ~/sdn-project/experiments/diagnose_iperf3.py --runs 1
```

**Ubuntu — الفحوص المحلية القائمة، بدونMininet:**

```bash
PYTHONDONTWRITEBYTECODE=1 ~/sdn-lab/.venv/bin/python -m unittest discover -s ~/sdn-project/experiments -p 'check_*.py'
```

**Ubuntu — جاهزية وخروجiperf3 الحقيقي علىlocalhost فقط:**

```bash
PYTHONDONTWRITEBYTECODE=1 ~/sdn-lab/.venv/bin/python ~/sdn-project/experiments/check_iperf_startup.py
```

**Ubuntu — عرض خيارات دفعات التقييم:**

```bash
sudo python3 ~/sdn-project/experiments/compare_grid.py --help
```
