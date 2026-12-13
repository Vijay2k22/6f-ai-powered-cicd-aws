import os,json,base64,urllib.request
e=os.environ
req=urllib.request.Request(e['ACTIONS_ID_TOKEN_REQUEST_URL']+'&audience=sts.amazonaws.com',headers={'Authorization':'Bearer '+e['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})
token=json.load(urllib.request.urlopen(req,timeout=15))['value']
sub=json.loads(base64.urlsafe_b64decode(token.split('.')[1]+'==='))['sub']
policy={'Version':'2012-10-17','Statement':[{'Effect':'Allow','Principal':{'Federated':'arn:aws:iam::207567780804:oidc-provider/token.actions.githubusercontent.com'},'Action':'sts:AssumeRoleWithWebIdentity','Condition':{'StringEquals':{'token.actions.githubusercontent.com:aud':'sts.amazonaws.com','token.actions.githubusercontent.com:sub':sub}}}]}
with open(e['GITHUB_STEP_SUMMARY'],'a') as f:
 print('### IAM trust policy for main\n```json\n'+json.dumps(policy,indent=2)+'\n```',file=f)
