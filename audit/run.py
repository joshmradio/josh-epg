import gzip, io, sys, time, urllib.request, concurrent.futures as cf, xml.etree.ElementTree as ET, os, json
from datetime import datetime, timezone, timedelta
UA={"User-Agent":"Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
SRC=["https://vcicio.github.io/US-EPG/merged_epg.xml.gz"]+["https://epgshare01.online/epgshare01/epg_ripper_%s.xml.gz"%n for n in
 "US1 US2 US_LOCALS1 US_LOCALS2 US_SPORTS1 UK1 UK2 CA1 CA2 IE1 AU1 DIRECTVSPORTS1 FANDUEL1 BEIN1 PLEX1 CH1".split()]
os.makedirs("audit/out",exist_ok=True)
now=datetime.now(timezone.utc); end=now+timedelta(hours=36)
def t(s):
    try: return datetime.strptime(s[:14],"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)-timedelta(hours=int(s[16:18] or 0)*(1 if s[15:16]!='-' else -1)) if len(s)>15 else datetime.strptime(s[:14],"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except Exception: return None
summary={}
for u in SRC:
    name=u.rsplit('/',1)[-1].replace('.xml.gz','')
    try:
        data=urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=180).read()
        if data[:2]==b'\x1f\x8b': data=gzip.decompress(data)
        names={}; cnt={}
        for ev,el in ET.iterparse(io.BytesIO(data),events=("end",)):
            if el.tag=="channel":
                names[el.get("id")]=[d.text or "" for d in el.findall("display-name")]; el.clear()
            elif el.tag=="programme":
                st=t(el.get("start","")); 
                if st and now-timedelta(hours=3)<st<end: cnt[el.get("channel")]=cnt.get(el.get("channel"),0)+1
                el.clear()
        with open(f"audit/out/src_{name}.tsv","w") as f:
            for i,n in names.items(): f.write(f"{i}\t{cnt.get(i,0)}\t{' | '.join(n)}\n")
        summary[name]=len(names)
    except Exception as e: summary[name]="ERR "+str(e)[:100]
json.dump(summary,open("audit/out/summary.json","w"),indent=1)
def chk(u):
    for m in ("HEAD","GET"):
        try:
            r=urllib.request.urlopen(urllib.request.Request(u,method=m,headers=UA),timeout=20)
            ct=r.headers.get("Content-Type",""); 
            if m=="HEAD" and r.status>=400: continue
            return f"{r.status}\t{ct}"
        except urllib.error.HTTPError as e:
            if m=="GET": return f"{e.code}\t"
        except Exception as e:
            if m=="GET": return f"ERR\t{type(e).__name__}"
    return "ERR\t"
urls=[l.strip() for l in open("audit/logos.txt") if l.strip()]
with cf.ThreadPoolExecutor(48) as ex: res=list(ex.map(chk,urls))
with open("audit/out/logos_status.tsv","w") as f:
    for u,r in zip(urls,res): f.write(f"{r}\t{u}\n")
print(summary)
