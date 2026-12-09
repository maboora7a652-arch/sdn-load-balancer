from pathlib import Path
import struct,json,collections,bisect,os
import argparse
parser=argparse.ArgumentParser(description='Analyze a stopped iperf3 diagnostic: TCP-reassembled OpenFlow, LLDP, port status and observation gaps. Derived analysis only; raw inputs are unchanged.')
parser.add_argument('folder',type=Path)
folder=parser.parse_args().folder

def packets(path):
 data=path.read_bytes();endian='<' if data[:4]in(b'\xd4\xc3\xb2\xa1',b'\x4d\x3c\xb2\xa1')else'>';nano=data[:4]in(b'\x4d\x3c\xb2\xa1',b'\xa1\xb2\x3c\x4d');offset=24
 while offset+16<=len(data):
  sec,sub,size,_=struct.unpack_from(endian+'IIII',data,offset);offset+=16
  if offset+size>len(data):break
  p=data[offset:offset+size];offset+=size
  if len(p)<34 or p[12:14]!=b'\x08\x00':continue
  ip=14;ihl=(p[ip]&15)*4;proto=p[ip+9];start=ip+ihl;total=struct.unpack_from('!H',p,ip+2)[0]
  yield sec+sub/(1e9 if nano else 1e6),p,proto,start,ip+total

def lldp(frame):
 if len(frame)<14 or frame[12:14]!=b'\x88\xcc':return None
 offset=14;dpid=port=None
 while offset+2<=len(frame):
  header=struct.unpack_from('!H',frame,offset)[0];offset+=2;typ=header>>9;length=header&511;value=frame[offset:offset+length];offset+=length
  if typ==1 and value[1:].startswith(b'dpid:'):dpid=int(value[6:].decode(),16)
  elif typ==2 and len(value)==5:port=struct.unpack('!I',value[1:])[0]
  elif typ==0:break
 return dpid,port

streams=collections.defaultdict(list);packet_times=[]
for t,p,proto,start,end in packets(folder/'openflow.pcap'):
 if proto!=6 or len(p)<start+20:continue
 src,dst,seq=struct.unpack_from('!HHI',p,start);length=(p[start+12]>>4)*4;payload=p[start+length:min(end,len(p))];packet_times.append(t)
 if payload:streams[(src,dst)].append((seq,payload,t))
messages=[];features={};gaps=[]
for key,segs in streams.items():
 base=segs[0][0];chunks=sorted((((seq-base)&0xffffffff,payload,t)for seq,payload,t in segs),key=lambda x:(x[0],x[2]));position=0;buffer=b''
 for offset,payload,t in chunks:
  if offset>position:gaps.append((key,position,offset));break
  trim=position-offset
  if trim>=len(payload):continue
  payload=payload[trim:];position+=len(payload);buffer+=payload
  while len(buffer)>=8:
   ver,typ,size,xid=struct.unpack_from('!BBHI',buffer)
   if ver!=4 or size<8:raise ValueError((key,ver,typ,size,buffer[:30]))
   if len(buffer)<size:break
   body=buffer[8:size];buffer=buffer[size:];messages.append((t,key,typ,body))
   if typ==6 and key[1]==6653:features[key[0]]=struct.unpack_from('!Q',body)[0]
events=[];status=[]
for t,key,typ,body in messages:
 dp=features.get(key[1]if key[0]==6653 else key[0])
 if typ==13:
  alen=struct.unpack_from('!H',body,8)[0];frame=body[16+alen:];src=lldp(frame)
  if src:
   action=body[16:16+alen];out=struct.unpack_from('!I',action,4)[0]if len(action)>=8 else None
   events.append(dict(time=t,kind='send',switch=dp,port=out,src=src))
 elif typ==10 and len(body)>=20:
  mlen=struct.unpack_from('!H',body,18)[0];frame=body[16+(mlen+7)//8*8+2:];src=lldp(frame)
  if src:
   incoming=None;off=20;limit=16+mlen
   while off+4<=limit:
    hdr=struct.unpack_from('!I',body,off)[0];n=hdr&255
    if ((hdr>>9)&127)==0:incoming=struct.unpack_from('!I',body,off+4)[0]
    off+=4+n
   events.append(dict(time=t,kind='receive',switch=dp,port=incoming,src=src))
 elif typ==12:status.append(dict(time=t,switch=dp,reason=body[0],port=struct.unpack_from('!I',body,8)[0],config=struct.unpack_from('!I',body,40)[0],state=struct.unpack_from('!I',body,44)[0]))
events.sort(key=lambda x:x['time']);packet_times.sort();r=json.loads((folder/'diagnostic.json').read_text());d=json.loads((folder/Path(r['accuracy_file']).name).read_text());error=d['error_unix'];begin=d['started_unix']
print('FEATURE DPIDs',sorted(features.values()),'messages',len(messages),'LLDP events',len(events),'stream gaps',gaps[:5])
print('PORT STATUS before calibration error', [x for x in status if begin<=x['time']<=error])
print('Largest OpenFlow capture gaps during measurement:',sorted(((b-a,a,b)for a,b in zip(packet_times,packet_times[1:])if begin<=a<b<=error),reverse=True)[:5])
print('LLDP events around first expiry:')
for x in events:
 if error-20<=x['time']<=error and (x['switch']in(1,2,9)or x['src'][0]in(1,2,9)):print(x)
for kind in ['send','receive']:
 ts=[x['time']for x in events if x['kind']==kind and begin<=x['time']<=error]
 print('LLDP',kind,'largest gaps:',sorted(((b-a,a,b)for a,b in zip(ts,ts[1:])),reverse=True)[:4])
rows=[json.loads(x)for x in (folder/'observations.jsonl').read_text().splitlines()]
print('Slow REST observations:')
for row in rows:
 elapsed=row['finished_monotonic']-row['monotonic']
 if elapsed>2:print(row['unix'],row['monotonic'],'duration',elapsed,'status',row.get('status'),'load',row.get('load_average'))
print('CPU around gap:')
for row in rows:
 if error-20<=row['unix']<=error:
  raw=row.get('controller_proc_stat','');parts=raw[raw.rfind(')')+2:].split();cpu=(int(parts[11])+int(parts[12]))/os.sysconf('SC_CLK_TCK')if parts else None
  print(round(row['unix'],3),round(row['finished_monotonic']-row['monotonic'],3),'controller_cpu_seconds',cpu)
udp=collections.defaultdict(list)
for t,p,proto,start,end in packets(folder/'sender.pcap'):
 if proto==17 and len(p)>=start+8:
  src,dst,length=struct.unpack_from('!HHH',p,start)
  if dst==5712:udp[length-8].append(t)
print('Third run UDP payload sizes and timelines:')
for size,ts in udp.items():print(size,'packets',len(ts),'first',ts[0],'last',ts[-1],'largest gaps',sorted(((b-a,a,b)for a,b in zip(ts,ts[1:])),reverse=True)[:3])
(folder/'openflow-events.json').write_text(json.dumps(dict(features=features,lldp=events,port_status=status,packet_times=packet_times),indent=2))
