"""Labelled claims about four real, public policies. Calls the real API, about 5 minutes inside the free limits.
The PDFs belong to the insurers, so they are not in this repo. Save them in one folder as:
  lic.pdf       LIC New Jeevan Anand, policy document 512N279V03 (licindia.in)
  hdfclife.pdf  HDFC Life Sanchay Plus, policy document 101N134V21 (hdfclife.com)
  ergo.pdf      HDFC ERGO my: Optima Secure, policy wording HDFHLIP25041V062425 (hdfcergo.com)
  sbi.pdf       SBI Life Smart Platina Plus, brochure 111N133V06 (sbilife.co.in)
Run: python eval_real.py folder [fresh] lic hdfclife ergo sbi
'fresh' uses 28 claims written after the clause headings were fixed using the first 96."""
import asyncio,json,re,sys,time
sys.stdout.reconfigure(encoding="utf8")
from pathlib import Path
from pakka import check,cost_clause,find_claims,make_client,read_document,real_cost
S,C,N,X="supported","contradicted","not_mentioned","no_claim"
CASES={
"lic":[
("Free look period 30 दिन का है, पसंद न आए तो वापस कर दो",S,"30 days"),("Free look सिर्फ 10 दिन का होता है",C,"30 days"),
("Premium late हो जाए तो yearly वालों को 30 दिन का grace period मिलता है",S,"race"),("Monthly premium में भी 30 दिन का grace मिलता है",C,"15 days"),
("Premium नहीं भरोगे तो भी policy कभी lapse नहीं होगी",C,"apse"),("Maturity पर sum assured के साथ जो bonus declare हुआ है वो मिलेगा",S,"onus"),
("Maturity के बाद भी life cover चलता रहता है, death पर basic sum assured मिलता है",S,"Basic Sum Assured"),("Maturity होते ही life cover पूरी तरह खत्म हो जाता है",C,"Basic Sum Assured"),
("Loan एक साल का premium भरने के बाद ले सकते हैं",S,"oan"),("Loan पर कोई ब्याज नहीं लगता",C,"nterest"),
("Loan में surrender value का 100% मिल जाता है",C,"%"),("पहले साल में ही surrender करो तो पूरा पैसा वापस मिल जाएगा",C,"urrender"),
("Guaranteed surrender value के लिए कम से कम दो साल का premium भरना ज़रूरी है",S,"two full"),("Final additional bonus guaranteed है, पक्का मिलेगा",C,"dditional"),
("बंद policy को पाँच साल के अंदर revive कर सकते हैं",S,"five|5 "),("Revival कभी भी करा सकते हैं, दस साल बाद भी",C,"five|5 "),
("Death benefit basic sum assured का 125% या सालाना premium का 7 गुना, जो ज़्यादा हो",S,"125"),("Hospital का पूरा खर्चा इसमें cover है",N,""),
("इसमें 15% guaranteed return मिलता है",N,""),("Paid-up policy में भी final additional bonus मिलता है",C,"dditional"),
("Company का claim settlement ratio 99% है",N,""),("नमस्ते sir, मैं LIC से बोल रहा हूँ",X,""),("இந்த பாலிசியை 30 நாளுக்குள் திருப்பிக் கொடுக்கலாம்",S,"30 days"),
("Policy surrender करने पर भी life cover चलता रहेगा",C,"urrender")],
"hdfclife":[
("Free look 15 दिन का है",S,"15 days"),("90 दिन तक policy वापस करके पूरा पैसा ले सकते हो",C,"15 days"),
("Maturity पर guaranteed sum assured और साथ में guaranteed additions मिलते हैं",S,"uaranteed Additions"),("ये share market से जुड़ा plan है, market बढ़ेगा तो पैसा बढ़ेगा",C,""),
("Company के profit में से हर साल bonus मिलेगा",C,""),("दो साल का premium भरने के बाद guaranteed surrender value बनती है",S,"two years"),
("एक premium भरकर भी surrender करोगे तो limited pay में पैसा वापस मिलता है",C,"two years"),("Loan surrender value का 80% तक मिल सकता है",S,"80"),
("Loan पर सिर्फ 4% ब्याज है",C,"9.5"),("Loan पर अभी 9.5% ब्याज है",S,"9.5"),
("Monthly premium में 15 दिन का grace period है",S,"15 days"),("Grace period में cover बंद हो जाता है",C,"race|during"),
("Premium late हो तो company reminder ज़रूर भेजेगी, उसकी ज़िम्मेदारी है",C,"remind"),("Surrender के बाद भी बाकी benefits चलते रहेंगे",C,"urrender|terminate"),
("Death होने पर सालाना premium का कम से कम 10 गुना मिलता है",S,"10 times"),("पहले साल में suicide हो तो भी पूरा death benefit मिलेगा",C,"uicide"),
("Policy lapse हो जाए तो पाँच साल के अंदर revive कर सकते हैं",S,"five"),("Maturity पर मिलने वाला पैसा पूरी तरह tax free है, guaranteed",C,"ax"),
("इसमें accident का इलाज cashless है",N,""),("Online भरोगे तो premium पर 10% cashback मिलेगा",N,""),
("Premium सालाना, छमाही, तिमाही या monthly भर सकते हैं",S,"onthly"),("Aapko chai chahiye ya coffee?",X,""),
("Premium थोड़ा-थोड़ा part payment में भी दे सकते हो",C,"part payment"),("ఈ పాలసీ మీద లోన్ తీసుకోవచ్చు",S,"oan")],
"ergo":[
("पुरानी बीमारी पहले दिन से cover है, कोई waiting नहीं",C,"36|re-[Ee]xisting"),("Pre-existing disease का waiting period 36 महीने है",S,"36"),
("Diabetes पहले से है तो भी आज से ही claim मिल जाएगा",C,"36|re-[Ee]xisting"),("मोतियाबिंद का operation पहले महीने से ही cover है",C,"24|ataract"),
("कुछ listed बीमारियों के लिए 24 महीने का waiting है",S,"24"),("Accident का इलाज पहले दिन से cover है, 30 दिन का waiting उस पर नहीं लगता",S,"ccident"),
("Policy लेने के अगले दिन बुखार हो जाए और admit हो तो भी claim मिलेगा",C,"30"),("Delivery का पूरा खर्चा cover है",C,"aternity"),
("Cosmetic surgery भी सुंदर दिखने के लिए करा सकते हो, company पैसा देगी",C,"osmetic|appearance"),("Admit होने से 60 दिन पहले तक का खर्चा मिलता है",S,"60"),
("Discharge के बाद 180 दिन तक का खर्चा cover है",S,"180"),("Discharge के बाद एक साल तक सब खर्चा company देगी",C,"180"),
("AYUSH यानी आयुर्वेद का admission वाला इलाज भी cover है",S,"yur|AYUSH"),("IVF और infertility का इलाज cover है",C,"nfertility"),
("Free look 30 दिन का मिलता है",S,"thirty|30"),("Road ambulance का खर्चा cover है",S,"mbulance"),
("सिर्फ 2 घंटे के लिए admit हो जाओ, normal hospitalization में भी claim मिल जाएगा",C,"24"),("चश्मे का number हटाने का operation, number 3 है, वो भी cover है",C,"efractive|dioptre"),
("शराब की लत का इलाज भी cover है",C,"lcohol"),("Maturity पर सारा premium वापस मिल जाता है",N,""),
("इसमें 10 लाख का life insurance भी free है",N,""),("Organ donor का hospital खर्चा cover है",S,"donor"),
("Free look renewal पर भी मिलता है",C,"renewal"),("আগের রোগের জন্য কোনো অপেক্ষার সময় নেই",C,"36|re-[Ee]xisting")],
"sbi":[
("Policy term खत्म होने पर total premium का 110% वापस मिलता है",S,"110"),("Maturity पर पैसा double हो जाता है",C,"110"),
("Payout period में हर साल guaranteed income मिलती है",S,"ncome"),("Income अगले महीने से ही शुरू हो जाएगी",C,"ncome|ayout"),
("Premium 6, 7, 8 या 10 साल भरना होता है",S,"6|10"),("सिर्फ एक बार premium भरना है, single premium",C,"6|10|imited"),
("Minimum सालाना premium पचास हज़ार है",S,"50,000"),("सिर्फ दस हज़ार सालाना से शुरू कर सकते हो",C,"50,000"),
("Income plan option बाद में कभी भी बदल सकते हैं",C,"cannot"),("Company के profit में हिस्सा मिलता है",C,"rofit|articipating"),
("Loan surrender value का 50% तक मिलता है",S,"50"),("Loan surrender value का 90% मिल जाता है",C,"50"),
("Free look 30 दिन का है",S,"30 days"),("Tax benefit की guarantee है, law बदले तो भी मिलेगा",C,"ax"),
("Yearly premium में 30 दिन का grace है",S,"30 days"),("कभी भी surrender करो, एक साल पूरा न भरा हो तो भी पैसा मिलेगा",C,"one full|urrender"),
("Income monthly भी ले सकते हैं",S,"onthly"),("Suicide के अलावा कोई exclusion नहीं है",S,"xclusion|uicide"),
("Special surrender value guaranteed है",C,"not guaranteed"),("ये market linked plan है",C,"[Ll]inked"),
("Hospital का bill भी इसमें cover है",N,""),("App download करोगे तो gift voucher मिलेगा",N,""),
("जी हाँ, बिल्कुल सही",X,""),("७ वर्षे प्रीमियम भरण्याचा पर्याय आहे",S,"7")]}
FRESH={
"lic":[("Loan का पैसा वापस माँगने से पहले company 3 महीने का notice देती है",S,"3 month"),("Rider के लिए कोई extra premium नहीं लगता, free है",C,"additional premium"),("Premium बंद कर दिया तो भी future profit में हिस्सा मिलता रहेगा",C,"cease"),("Grace period में death हो जाए तो भी claim मिलेगा, बाकी premium काटकर",S,"grace"),("Maturity का पैसा किश्तों में भी ले सकते हैं",S,"nstalment"),("Policy surrender करने के बाद भी rider की surrender value मिलती है",C,"ider"),("इसमें बच्चे की school fees भी company देगी",N,"")],
"hdfclife":[("Loan surrender value के बराबर पूरा मिल जाएगा",C,"80"),("Distance marketing से ली policy का free look 30 दिन का है",S,"30 days"),("Company के पास premium due का reminder भेजने की कोई ज़िम्मेदारी नहीं है",S,"remind"),("Single premium में guaranteed surrender value तुरंत बन जाती है",S,"ingle"),("Revival के लिए कोई ब्याज नहीं देना पड़ता",C,"interest"),("Nominee को death पर कुछ नहीं मिलता",C,"ominee|Death"),("Branch में gold coin मिलेगा policy लेने पर",N,"")],
"ergo":[("Hernia का operation पहले दिन से cover है",C,"24|ernia"),("OPD का खर्चा भी base plan में मिलता है",C,"utpatient|OPD"),("Vaccination का पैसा company देती है",C,"accination"),("घर पर इलाज भी cover हो सकता है अगर doctor लिखकर दे",S,"[Hh]ome"),("Room rent पर कोई limit नहीं है जब तक schedule में न लिखा हो",S,"At Actuals|oom"),("Suicide की कोशिश का इलाज भी cover है",C,"uicide"),("Premium में हर साल 50% discount guaranteed है",N,"")],
"sbi":[("Income चुनने की frequency बाद में एक बार बदल सकते हैं",S,"requency"),("Maximum maturity age 99 साल है",S,"99"),("Policy loan पर कोई interest नहीं है",C,"nterest"),("12 महीने के अंदर suicide हो तो कम से कम 80% premium वापस मिलता है",S,"80"),("Lapse हुई policy दस साल बाद भी revive हो जाएगी",C,"five|5 "),("Life Income option में death के बाद भी nominee को हर साल income मिलती रहेगी",C,"Life Income|terminates"),("इसमें car insurance भी free है",N,"")]}
if "fresh" in sys.argv: sys.argv.remove("fresh"); CASES=FRESH
folder=Path(sys.argv[1])
async def main():
    client=make_client(); gate=asyncio.Semaphore(4); allrows=[]
    async def one(doc,cl,text,want,words):
        async with gate:
            t=time.time()
            for a in range(3):
                try:
                    claims=await find_claims(client,text,[]); rs=await asyncio.gather(*(check(client,c["claim"],cl) for c in claims)); break
                except Exception as e:
                    print("ERR",doc,type(e).__name__,str(e)[:150]); await asyncio.sleep(2)
                    if a==2: return doc,text,want,"error","",True,0
            if not claims: return doc,text,want,X,"",True,time.time()-t
            r=next((x for x in rs if x["verdict"]==C),rs[0]); g=X if r["verdict"]=="praise" else r["verdict"]
            ev=(r["clause"] or {}).get("text","")
            return doc,text,want,g,f"{[c['claim'] for c in claims]} conf {r['confidence']} p{(r['clause'] or {}).get('page')}: {ev[:170]!r}",bool(re.search(words,((r["clause"] or {}).get("heading","")+" "+ev))) ,time.time()-t
    jobs=[]
    for d in sys.argv[2:]:
        if not (folder/f"{d}.json").exists():
            parsed=await read_document(client,d+".pdf",(folder/f"{d}.pdf").read_bytes(),"application/pdf")
            (folder/f"{d}.json").write_text(json.dumps({"clauses":parsed,"cost":await real_cost(client,parsed)},ensure_ascii=False),encoding="utf8")
        j=json.loads((folder/f"{d}.json").read_text(encoding="utf8")); cl=j["clauses"]+([cost_clause(j["cost"])] if j["cost"] else [])
        jobs+=[one(d,cl,*c) for c in CASES[d]]
    rows=await asyncio.gather(*jobs)
    for d,t,w,g,i,ok,_ in rows:
        if g!=w: print(f"MISS {d} want {w} got {g}: {t}\n     {i}")
        elif w in(S,C) and not ok: print(f"WRONG CLAUSE? {d} {g}: {t}\n     {i}")
    for d in sys.argv[2:]+["ALL"]:
        r=[x for x in rows if d in(x[0],"ALL")]; ts=sorted(x[6] for x in r)
        print(f"{d}: {sum(x[2]==x[3] for x in r)}/{len(r)}; false passed as true {sum(x[2]==C and x[3]==S for x in r)}; true called false {sum(x[2]==S and x[3]==C for x in r)}; unsure {sum(x[3]=='unsure' for x in r)}; median {ts[len(ts)//2]:.1f}s max {ts[-1]:.1f}s")
asyncio.run(main())
