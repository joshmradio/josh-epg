import urllib.request,time
UA={"User-Agent":"JoshIPTV-logo-check/1.0 (https://github.com/joshmradio/josh-epg)"}
out=[]
for u in [l.strip() for l in open("audit/recheck.txt") if l.strip()]:
    r="ERR"
    for i in range(3):
        try:
            x=urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=20); r=f"{x.status}\t{x.headers.get('Content-Type','')}"; break
        except urllib.error.HTTPError as e: r=str(e.code); time.sleep(5)
        except Exception as e: r="ERR "+type(e).__name__; time.sleep(3)
    out.append(f"{r}\t{u}"); time.sleep(1.5)
open("audit/out/recheck.tsv","w").write("\n".join(out)+"\n")
