# Testing Publish to domain repo in a personal AWS account

This walks through a brand-new personal AWS account, from sign-up to a deployed Glue job, using exactly what PRISM's Publish to domain repo writes (D86, D87): the CloudFormation template, the job config, `prism/deploy/buildspec.yml` and `prism/deploy/parameters.json`. The deploy goes through AWS CodePipeline with a GitHub connection, as the organisation does it. Expect about an hour the first time.

What you get at the end: a pull request from PRISM merged in your test domain repository, a pipeline that uploads the specs and job configs to S3 and deploys one CloudFormation stack, and a Glue job `dev-prism-finance-accounting-adyen-adyen-settlement-detail` defined in your account. Running that job needs LUMEN's first release (step 11).

Placeholders: `<owner>/<repo>` is your test domain repository on GitHub, `<account-id>` your 12-digit AWS account ID, `<region>` the region you pick in step 2. Every name below can be changed, as long as you change it everywhere.

## 1. Create the account and protect it

1. Sign up at aws.amazon.com. New accounts choose a **Free plan** (credits, closes after 6 months or when the credits run out) or a **Paid plan**. The Free plan is enough here: CloudFormation, CodeBuild, CodePipeline, Glue (defining jobs) and S3 are all available on it. Check the expiry date on the Billing console's Credits page.
2. Signed in as the root user: **IAM > Dashboard > Add MFA** for the root user.
3. **Billing and Cost Management > Budgets > Create budget**:
   - the **Zero spend budget** template, with your email; and
   - a **Monthly cost budget** of, say, 10 USD with alerts at 50% and 100%. Under the budget's advanced options, leave **credits** out of the charges it counts: budgets count credits as negative cost by default, so a budget that includes them stays quiet while the credits run down.
4. **Billing preferences**: turn on Free Tier usage alerts.

## 2. Pick one region

Use one region for everything (the pipeline, the connection, the buckets, the stack and the Glue job), normally the one nearest you, for example `ap-southeast-2` (Sydney) or `us-east-1`. Glue 5.1, which the templates use by default, is available in every commercial region. Select it in the console's region menu before each step.

## 3. An administrator user instead of root

1. **IAM > Users > Create user**: name `admin`, **Provide user access to the AWS Management Console**, a password of your own.
2. **Attach policies directly**: `AdministratorAccess`. Create.
3. Sign out, sign in with the account ID, `admin` and the password, and add MFA to `admin` (**IAM > Users > admin > Security credentials > Assign MFA device**).
4. From here on, use `admin`, never root. For commands, use **AWS CloudShell** (the terminal icon at the top of the console): it is already signed in as you, so no access keys are needed.

(IAM Identity Center is AWS's preferred way for people to sign in. For a one-person test account, an IAM user with MFA is simpler.)

## 4. Two S3 buckets

The templates create only the job: buckets and roles are parameters, owned by shared infrastructure (Terraform in the organisation; by hand here). In CloudShell:

```bash
REGION=<region>
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
ARTIFACTS=prism-test-$ACCOUNT-artifacts     # specs, job configs, and LUMEN's releases
WAREHOUSE=prism-test-$ACCOUNT-warehouse     # the Iceberg warehouse
for b in $ARTIFACTS $WAREHOUSE; do
  aws s3api create-bucket --bucket $b --region $REGION \
    $( [ "$REGION" = us-east-1 ] || echo --create-bucket-configuration LocationConstraint=$REGION )
done
echo $ACCOUNT $ARTIFACTS $WAREHOUSE
```

New buckets block public access and are encrypted by default.

## 5. The Glue job role

The role the job runs as (`JobRoleArn`). In CloudShell, with the variables from step 4:

```bash
cat > trust.json <<'EOF'
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
  "Principal": {"Service": "glue.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
EOF
cat > job-s3.json <<EOF
{"Version": "2012-10-17", "Statement": [
  {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": ["arn:aws:s3:::$ARTIFACTS", "arn:aws:s3:::$WAREHOUSE"]},
  {"Effect": "Allow", "Action": ["s3:GetObject"], "Resource": "arn:aws:s3:::$ARTIFACTS/*"},
  {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], "Resource": "arn:aws:s3:::$WAREHOUSE/*"}
]}
EOF
aws iam create-role --role-name prism-test-glue-job --assume-role-policy-document file://trust.json
aws iam attach-role-policy --role-name prism-test-glue-job \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSGlueServiceRole
aws iam put-role-policy --role-name prism-test-glue-job --policy-name prism-test-s3 --policy-document file://job-s3.json
echo arn:aws:iam::$ACCOUNT:role/prism-test-glue-job
```

`AWSGlueServiceRole` covers the Glue Data Catalog and CloudWatch logs; the inline policy gives read on the artefacts and read and write on the warehouse.

## 6. Publish from PRISM into the test repository

1. The test repository on GitHub needs at least one commit on `main` (a README is enough).
2. PRISM **Settings > Domain repositories**: paste a fine-grained token with **Contents**, **Pull requests** and **Workflows** (read and write) on that repository. Workflows is needed because PRISM adds `.github/workflows/prism-checks.yml`.
3. On the `finance_accounting` domain page: **Edit domain > Link a repository**: `<owner>/<repo>`, base branch `main`, **Deploys with: AWS CodePipeline**, both boxes under Repository layout ticked. Press **Test**: all three steps should pass. **Save details**.
4. Open `adyen_settlement_detail` and press **Publish to domain repo**. The dialog lists:

   | File | What it is |
   | --- | --- |
   | `prism/specs/adyen/adyen_settlement_detail.yaml` | The spec |
   | `prism/generated/jobs/adyen/adyen_settlement_detail.json` | The `prism-job/v1` job config |
   | `prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml` | The Glue job template |
   | `prism/prism.lock` | The LUMEN release (`0.1.0` unless you changed it on the link) |
   | `prism/ci/prism_check.py`, `.github/workflows/prism-checks.yml` | The pull request checks |
   | `prism/deploy/buildspec.yml`, `prism/deploy/parameters.json` | What the pipeline runs, and its parameters |

5. **Open pull request**. On GitHub the **PRISM checks** run on it: the spec digest, `prism.lock` and template checks and cfn-lint pass; the data tests show as deferred (no LUMEN yet) or not applicable (no fixtures).
6. Merge the pull request.

## 7. Fill in the parameters

On GitHub, edit `prism/deploy/parameters.json` on `main` (pencil icon, commit to `main`), with your values from steps 4 and 5:

```json
{
  "Parameters": {
    "Environment": "dev",
    "JobRoleArn": "arn:aws:iam::<account-id>:role/prism-test-glue-job",
    "DomainArtifactUri": "s3://prism-test-<account-id>-artifacts/domains/finance_accounting",
    "WarehouseUri": "s3://prism-test-<account-id>-warehouse/warehouse",
    "LumenArtifactBucket": "prism-test-<account-id>-artifacts",
    "LumenImageUri": ""
  },
  "Tags": {
    "managed-by": "prism"
  }
}
```

`LumenImageUri` is only for Lambda jobs; an empty value keeps the template's default. PRISM writes this file once and never changes it, so your values stay.

## 8. Connect AWS to GitHub

**Developer Tools > Settings > Connections > Create connection** (in your region):

1. Provider **GitHub**, name `prism-github`, **Connect to GitHub**.
2. **Install a new app**: GitHub asks where to install the "AWS Connector for GitHub" app; pick your account and **Only select repositories** with the test repository. Back in AWS, **Connect**.
3. The connection's status must read **Available**.

## 9. The pipeline

Create it after step 7, because creating a pipeline starts a first run at once.

**CodePipeline > Create pipeline > Build custom pipeline**:

1. **Pipeline settings**: name `prism-test-deploy`, execution mode **Queued**, **New service role** (let it create one).
2. **Source**: provider **GitHub (via GitHub App)**, connection `prism-github`, repository `<owner>/<repo>`, default branch `main`, output artifact format **CodePipeline default**. Under **Trigger**, keep the push trigger on branch `main`; optionally add a file path filter `prism/**` so commits outside PRISM's folder do not deploy.
3. **Build**: provider **AWS CodeBuild**, **Create project**:
   - name `prism-test-deploy`;
   - environment: **Managed image**, **EC2**, operating system **Amazon Linux**, runtime **Standard**, the latest image; **New service role** (CodeBuild names it `codebuild-prism-test-deploy-service-role`);
   - buildspec: **Use a buildspec file**, name `prism/deploy/buildspec.yml`;
   - logs: CloudWatch on (the default). **Continue to CodePipeline**.
4. **Test** and **Deploy** stages: skip both (the build step deploys).
5. **Create pipeline**. The first run starts; let its build fail on permissions or wait, and add them now.

**The CodeBuild role's permissions.** The role CodeBuild created can already read the source and write logs. Add what the buildspec does (upload, deploy the stack; CloudFormation runs with this role's permissions, since no stack role is passed). In CloudShell, with the variables from step 4:

```bash
cat > codebuild-deploy.json <<EOF
{"Version": "2012-10-17", "Statement": [
  {"Sid": "Upload", "Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": "arn:aws:s3:::$ARTIFACTS"},
  {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
   "Resource": "arn:aws:s3:::$ARTIFACTS/domains/*"},
  {"Sid": "Stacks", "Effect": "Allow", "Action": [
     "cloudformation:CreateChangeSet", "cloudformation:DescribeChangeSet", "cloudformation:ExecuteChangeSet",
     "cloudformation:DeleteChangeSet", "cloudformation:DescribeStacks", "cloudformation:DescribeStackEvents"],
   "Resource": "arn:aws:cloudformation:$REGION:$ACCOUNT:stack/dev-prism-*/*"},
  {"Effect": "Allow", "Action": ["cloudformation:GetTemplateSummary", "cloudformation:ValidateTemplate"], "Resource": "*"},
  {"Sid": "GlueJobs", "Effect": "Allow", "Action": [
     "glue:CreateJob", "glue:UpdateJob", "glue:DeleteJob", "glue:GetJob",
     "glue:TagResource", "glue:UntagResource", "glue:GetTags"],
   "Resource": "arn:aws:glue:$REGION:$ACCOUNT:job/dev-prism-*"},
  {"Sid": "PassJobRole", "Effect": "Allow", "Action": "iam:PassRole",
   "Resource": "arn:aws:iam::$ACCOUNT:role/prism-test-glue-job",
   "Condition": {"StringEquals": {"iam:PassedToService": "glue.amazonaws.com"}}}
]}
EOF
aws iam put-role-policy --role-name codebuild-prism-test-deploy-service-role \
  --policy-name prism-deploy --policy-document file://codebuild-deploy.json
```

Then **CodePipeline > prism-test-deploy > Release change** to run it again. (For a Lambda job, also allow `lambda:CreateFunction`, `UpdateFunctionCode`, `UpdateFunctionConfiguration`, `GetFunction`, `DeleteFunction`, `TagResource` on `function:dev-prism-*`, pass the role to `lambda.amazonaws.com`, and set `LumenImageUri`.)

## 10. Check that it deployed

- **CodePipeline**: both stages green. The build log (**Details** on the Build stage) shows the `aws s3 sync` lines and `Deploying dev-prism-finance-accounting-adyen-adyen-settlement-detail from prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml`.
- **CloudShell**:

```bash
STACK=dev-prism-finance-accounting-adyen-adyen-settlement-detail
aws cloudformation describe-stacks --stack-name $STACK --query 'Stacks[0].StackStatus'   # CREATE_COMPLETE
aws glue get-job --job-name $STACK \
  --query 'Job.{Name:Name,Glue:GlueVersion,Script:Command.ScriptLocation,Config:DefaultArguments."--job_config_uri"}'
aws s3 ls s3://$ARTIFACTS/domains/finance_accounting/prism/ --recursive
```

  The Glue job's `--job_config_uri` points at `s3://<artifacts>/domains/finance_accounting/prism/generated/jobs/adyen/adyen_settlement_detail.json`, which the last command lists, next to the spec.
- **PRISM**: the object page shows **Merged · deploys in CodePipeline** for the pull request.
- **Again with a change**: edit the spec in PRISM, approve and publish version 2, Publish to domain repo, merge. The pipeline runs by itself and the stack moves to `UPDATE_COMPLETE`, with `prism:spec-version` 2 on the job's tags.

If the build fails, its log names the step: `Set JobRoleArn in prism/deploy/parameters.json` (step 7), an `AccessDenied` on S3, CloudFormation or Glue (step 9's policy), or a stack in `ROLLBACK_COMPLETE` (read its events with `aws cloudformation describe-stack-events --stack-name $STACK`, then `aws cloudformation delete-stack --stack-name $STACK` before running again).

## 11. What waits for LUMEN's first release

Everything above works today. **Running** the job does not: the Glue job points at LUMEN's files, which do not exist yet:

- `s3://<artifacts>/lumen/0.1.0/glue/lumen_glue_entry.py` (the job's script)
- `s3://<artifacts>/lumen/0.1.0/glue/lumen-0.1.0-py3-none-any.whl` (installed with `--additional-python-modules`)

Starting the job now fails within a minute and costs a few cents, so leave it. Once LUMEN publishes release 0.1.0 (the version in `prism.lock`): copy those two files to that place, put the synthetic landing files where LUMEN's release notes say, then start one run:

```bash
aws glue start-job-run --job-name $STACK --arguments '{"--business_date":"2026-12-05"}'
aws glue get-job-runs --job-name $STACK --max-items 1 --query 'JobRuns[0].{State:JobRunState,Error:ErrorMessage}'
```

The pull request checks' data tests also wait for LUMEN: they need its `lumen.check` module and a pip index URL (secret `LUMEN_PIP_INDEX_URL` in the repository) to install it from (`docs/domain-repo-publish.md`). Synthetic data only, as everywhere in PRISM.

## 12. Clean up

Nothing here costs money while idle except a few cents of S3 storage, but to remove it all (CloudShell, variables from step 4):

```bash
aws cloudformation delete-stack --stack-name dev-prism-finance-accounting-adyen-adyen-settlement-detail  # removes the Glue job
aws codepipeline delete-pipeline --name prism-test-deploy
aws codebuild delete-project --name prism-test-deploy
aws logs delete-log-group --log-group-name /aws/codebuild/prism-test-deploy
for b in $ARTIFACTS $WAREHOUSE $(aws s3 ls | awk '{print $3}' | grep '^codepipeline-'); do aws s3 rb s3://$b --force; done
aws iam delete-role-policy --role-name prism-test-glue-job --policy-name prism-test-s3
aws iam detach-role-policy --role-name prism-test-glue-job --policy-arn arn:aws:iam::aws:policy/service-role/AWSGlueServiceRole
aws iam delete-role --role-name prism-test-glue-job
```

Then, in the console: delete the `prism-github` connection (**Developer Tools > Settings > Connections**), the two service roles CodePipeline and CodeBuild created (**IAM > Roles**, names starting `AWSCodePipelineServiceRole-` and `codebuild-prism-test-deploy-service-role`, after removing their inline policies), and uninstall the "AWS Connector for GitHub" app on GitHub (**Settings > Applications**). Revoke the PRISM token on GitHub when you are done testing. To be certain nothing is left, close the account (**Account > Close account**); a Free plan account closes by itself when its credits or time run out.
