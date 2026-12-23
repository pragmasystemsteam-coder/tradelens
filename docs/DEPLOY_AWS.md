# Client demo on AWS (one EC2 server)

The same demo setup as `docs/DEPLOY_DEMO.md` (web, API, worker, PostgreSQL, Redis, HTTPS proxy
on one server with `deploy/docker-compose.demo.yml`), on an AWS EC2 server instead of Oracle.
Only steps 1-4 differ; from "Get the code onto the server" on, follow `DEPLOY_DEMO.md` steps 5-8.

You do the account, card and console steps. Nothing here needs a password or key in chat.

Time: about 1 hour the first time.

## 1. AWS account (you)

1. Sign up at <https://aws.amazon.com> (needs a card). New accounts get free credits that cover
   this server for months; check **Billing → Credits** after sign-up.
2. Set a spending alert: **Billing → Budgets → Create budget** (e.g. $20 monthly) so you get an
   email before anything is charged.
3. Top-right region selector: **Asia Pacific (Mumbai) ap-south-1**.

## 2. Create the server (you)

**EC2 → Instances → Launch instance**

| Setting | Value |
| --- | --- |
| Name | `tradelens-demo` |
| Image | **Ubuntu Server 24.04 LTS**, architecture **64-bit (Arm)** |
| Instance type | **t4g.small** (2 vCPU, 2 GB, allowed on the AWS Free Plan) |
| Key pair | **Create new key pair** → `tradelens-demo`, ED25519, `.pem` → it downloads |
| Network | Allow **SSH** from **My IP**; tick **Allow HTTPS** and **Allow HTTP** from the internet |
| Storage | **30 GB gp3** |

Do **not** pick a 1 GB type (t4g.micro / t3.micro): the app does not fit. If the demo feels slow,
upgrade the account to the Paid plan (credits still apply), stop the instance and use
**Actions → Instance settings → Change instance type → t4g.medium** (4 GB).

Then give the server a fixed address: **EC2 → Elastic IPs → Allocate** → select it →
**Associate** with `tradelens-demo`. Write down this **public IP** (it stays the same after
restarts; about $3.6/month while in use).

## 3. Log in from the Mac (you)

```bash
mv ~/Downloads/tradelens-demo.pem ~/.ssh/ && chmod 400 ~/.ssh/tradelens-demo.pem
ssh -i ~/.ssh/tradelens-demo.pem ubuntu@<PUBLIC_IP>
```

## 4. Prepare the server (on the server)

Swap space, so the 2 GB server can build the web app:

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Docker, from Docker's official script:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit
```

Log in again and check: `docker compose version`.

No extra firewall step is needed on AWS: the security group from step 2 already opens 80 and 443.

## 5-8. Code, settings, start, Razorpay webhook

Follow `docs/DEPLOY_DEMO.md` steps 5-8, with these AWS notes:

- Clone the branch with the latest work, for example
  `git clone -b day8 git@github.com:pragmasystemsteam-coder/tradelens.git`
  (deploy key as in step 5).
- `DEMO_HOST`: your domain pointing at the Elastic IP, or `<IP with dashes>.sslip.io`
  (e.g. `13-201-45-7.sslip.io`).
- `ssh -i ~/.ssh/tradelens-demo.pem ubuntu@<PUBLIC_IP>` replaces the Oracle login.
- The first build takes about 20-40 minutes on t4g.small.

## Stopping costs

- **Stop** the instance when the client is not looking (EC2 → Instance state → Stop): compute is
  not charged while stopped; the disk and Elastic IP still cost a little.
- **Terminate** the instance and **Release** the Elastic IP when the demo is over.
