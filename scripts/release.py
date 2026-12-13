import os,sys,json,subprocess,time,base64,hashlib,re,urllib.request
from pathlib import Path as P
from datetime import datetime
from zoneinfo import ZoneInfo
e=os.environ
target=e['TARGET']
assert target in ('Dev','Prod')
instance=e[target.upper()]
run=e['GITHUB_RUN_ID']+'-'+e['GITHUB_RUN_ATTEMPT']
sha=e['GITHUB_SHA']
bucket='s3://'+e['BUCKET']+'/'
prefix='artifacts/'+sha+'/'
action=sys.argv[1]
def aws(*args):
    return subprocess.check_output(['aws',*args,'--output','json']).decode()
def api(*args):
    return json.loads(aws(*args))
def put(file,key):
    aws('s3','cp',file,bucket+key,'--only-show-errors')
def get(key,file):
    aws('s3','cp',bucket+key,file,'--only-show-errors')
def digest(file):
    return hashlib.sha256(P(file).read_bytes()).hexdigest()
def render():
    data=json.loads(P('release.json').read_text())
    values={'ENV':'Development' if target=='Dev' else 'Production','HOST':'6f-web-'+target.lower(),
            'DATE':datetime.now(ZoneInfo('Asia/Kolkata')).strftime('%d %b %Y, %I:%M %p'),
            'VERSION':data['version'],'COLOR':'#008561' if target=='Dev' else '#b45309','JS':data['js']}
    html=data['html']
    for k,v in values.items():
        html=html.replace('@@'+k+'@@',v)
    P('page.html').write_text(html+'\n<!-- '+sha+' '+run+' -->\n')
if action=='check':
    assert e['AWS_REGION']=='ap-southeast-1'
    assert instance=={'Dev':'i-05e27ebc01d681321','Prod':'i-0963283aefeb53917'}[target]
    server=api('ec2','describe-instances','--instance-ids',instance)['Reservations'][0]['Instances'][0]
    assert server['State']['Name']=='running'
    assert dict((t['Key'],t['Value']) for t in server['Tags']).get('Environment')==target,'Verify Environment tag'
    assert api('ssm','describe-instance-information','--filters','Key=InstanceIds,Values='+instance)['InstanceInformationList'][0]['PingStatus']=='Online'
    aws('s3api','head-bucket','--bucket',e['BUCKET'])
    aws('sns','get-topic-attributes','--topic-arn',e['TOPIC'])
    aws('logs','describe-log-streams','--log-group-name',e['GROUP'],'--limit','1','--no-paginate')
    url='http://'+server['PublicIpAddress']+'/'
    P('url').write_text(url)
    print(target,instance,url)
elif action=='mapping':
    config=json.loads(P('app/environments.json').read_text())
    if config not in [{'environment':'Dev'},{'environment':'Prod'}]:
        P('failure').write_text('ENVIRONMENT_MISMATCH')
        sys.exit('Expected environment Dev or Prod')
elif action=='package':
    version=P('app/version.txt').read_text().strip()
    assert re.fullmatch(r'v[0-9]+(?:[.][0-9]+){1,2}',version)
    P('release.json').write_text(json.dumps(dict(requested=json.loads(P('app/environments.json').read_text())['environment'],version=version,html=P('app/index.html').read_text(),js=P('app/app.js').read_text()),sort_keys=True))
    if target=='Dev':
        put('release.json',prefix+'release.json')
    else:
        get(prefix+'dev-verified.sha256','verified')
        get(prefix+'release.json','tested')
        assert digest('release.json')==digest('tested')==P('verified').read_text(),'Deploy this commit to Dev first'
        P('tested').replace('release.json')
    render()
elif action=='deploy':
    encoded=base64.b64encode(P('page.html').read_bytes()).decode()
    script='''set -eu
cd /usr/share/nginx/html
tmp=$(mktemp .release.XXXXXX)
echo 'PAYLOAD' | base64 -d > "$tmp"
chmod 644 "$tmp"
mv -f "$tmp" index.html
if command -v restorecon >/dev/null; then restorecon index.html; fi
systemctl is-active nginx
'''.replace('PAYLOAD',encoded)
    cid=api('ssm','send-command','--instance-ids',instance,'--document-name','AWS-RunShellScript','--parameters',json.dumps({'commands':[script]}))['Command']['CommandId']
    args=['--command-id',cid,'--instance-id',instance]
    try:
        aws('ssm','wait','command-executed',*args)
    finally:
        result=api('ssm','get-command-invocation',*args)
        print(cid,result['Status'],result['StandardErrorContent'])
elif action=='verify':
    url=P('url').read_text()
    with urllib.request.urlopen(url,timeout=15) as r:
        assert r.read()==P('page.html').read_bytes(),'Unexpected page content'
    if target=='Dev':
        P('verified').write_text(digest('release.json'))
        put('verified',prefix+'dev-verified.sha256')
    print('Verified',url)
elif action=='report':
    status=e['RESULT']
    reason=P('failure').read_text().strip() if P('failure').exists() else ''
    url=P('url').read_text() if P('url').exists() else ''
    report=dict(environment=target,instance=instance,commit=sha,run=run,result=status,reason=reason,url=url,
        steps={k:v['outcome'] for k,v in json.loads(e['STEPS']).items()})
    payload=json.dumps(report)
    P('report.json').write_text(payload)
    subject='6F | '+target+' deployment | '+status
    message=subject+'\n'+reason+'\n'+url+'\nhttps://github.com/'+e['GITHUB_REPOSITORY']+'/actions/runs/'+e['GITHUB_RUN_ID']
    with open(e['GITHUB_STEP_SUMMARY'],'a') as f: print('### '+message,file=f)
    stream='deployment-'+target.lower()+'-'+run
    def logs():
        args=['--log-group-name',e['GROUP'],'--log-stream-name',stream]
        aws('logs','create-log-stream',*args)
        aws('logs','put-log-events',*args,'--log-events',json.dumps([dict(timestamp=int(time.time()*1000),message=payload)]))
    errors=[]
    for task in [lambda:put('report.json','deployments/'+target.lower()+'/'+run+'/report.json'),logs,
                 lambda:aws('sns','publish','--topic-arn',e['TOPIC'],'--subject',subject,'--message',message)]:
        try: task()
        except Exception as err: errors.append(str(err))
    if errors: sys.exit(str(errors))
