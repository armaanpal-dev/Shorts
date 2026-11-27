# Oracle Always Free deployment

The Vercel website remains at https://shortlist-shorts.vercel.app. An Oracle VM runs the API and media worker, so your PC can be off. No Oracle account, CLI credentials or server access were detected in this workspace; deployment has not happened yet.

## Create the server in your Oracle account

1. Sign in at https://cloud.oracle.com/ or create an account at https://www.oracle.com/cloud/free/. Complete identity verification yourself; do not send passwords, payment details or private keys in chat.
2. In your **home region**, open Compute → Instances → Create instance.
3. Select Ubuntu 24.04 (or 22.04) and **VM.Standard.A1.Flex**, with **2 OCPUs and 12 GB RAM**. Check the Always Free eligibility and your account's remaining allocation. This is the total planned A1 allocation, not additional to another server. Do not substitute a paid shape if capacity is unavailable.
4. Use a 50 GB boot volume to start, and check your account's remaining free volume allocation. Avoid paid add-ons and paid backup policies. The setup does not create a load balancer, database, GPU or other cloud service.
5. Use a public subnet with a public IPv4 address and an internet-gateway route. Add an SSH public key or generate/download a key pair in the console. Keep the private key on your computer.
6. Allow SSH TCP 22 from your own public IP. Allow public TCP 80 and 443 for HTTPS/certificate issuance, in both Oracle's networking rules and the VM's host firewall. Do not open ports 8080 or the Docker daemon publicly. Do not flush Oracle's default firewall rules.

Oracle's current documented free A1 allocation for Always Free tenancies is equivalent to 2 OCPUs / 12 GB, with shared monthly limits; capacity is not guaranteed and idle VMs may be reclaimed. Check the console before creating resources. Official source: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm

## Details needed to connect

Once the VM is running, provide its public IP, SSH username (usually `ubuntu`), and the **local path** to the private key file, not the key contents. We also need a hostname for HTTPS. If you have a domain, create a DNS A record such as `api.your-domain.com` pointing to the VM; let us know if you do not have one so we can choose an alternative before connecting Vercel.

## Prepared deployment files

`compose.oracle.yaml` applies a small-server configuration: one worker, CPU/thread limits, bounded memory and rotating logs. `deploy/oracle/settings.env.example` starts with local speech and extractive writing, short source limits, a small queue and 12-hour retention. The ARM-capable speech engine and FFmpeg run inside the Python 3.12 container.

Create an archive on Windows:

```powershell
python deploy/oracle/package.py
```

Transfer `.local-services/shortlist-oracle.tar.gz` to the VM using SCP or your preferred SSH tool. Extract it into a dedicated directory, then run there:

```sh
bash deploy/oracle/setup.sh api.your-domain.com https://shortlist-shorts.vercel.app
```

This installs Docker if missing, configures routing while preserving existing server settings/secrets, builds the ARM-native image, checks CPU inference, downloads the base speech model and starts HTTPS/API/worker. On a server with an existing incompatible Docker installation, fix the reported Compose prerequisite instead of removing existing containers. The script does not change Oracle cloud resources, reset firewalls, or update Vercel before public HTTPS is verified.

Check public readiness:

```sh
curl https://api.your-domain.com/api/health
```

Once it returns `worker_online: true`, update the already linked Vercel project from the local workspace:

```powershell
vercel deploy --prod --yes --build-env SHORTLIST_API_URL=https://api.your-domain.com --build-env SHORTLIST_ALLOW_UNCONNECTED=0
```

Finally test a short public spoken video you have permission to use. YouTube may block cloud IP addresses; verify live downloading on the actual VM before inviting other visitors. Free infrastructure does not guarantee unlimited processing or uptime. The current 2-core allocation can process only a modest queue at CPU speed.

## Operations

From the server's deployment directory:

```sh
sudo docker compose -f compose.yaml -f compose.public.yaml -f compose.oracle.yaml ps
sudo docker compose -f compose.yaml -f compose.public.yaml -f compose.oracle.yaml logs --tail=100 worker caddy
```

Docker and the containers are configured to restart after reboot. Keep job/model/certificate volumes when updating. Never use `down -v` unless you intend to delete their data. Do not upgrade the Oracle account, increase compute, or add resources to work around free-tier capacity without reviewing costs.

References: [Oracle Free Tier](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm), [Docker on Ubuntu/ARM64](https://docs.docker.com/engine/install/ubuntu/), [CTranslate2 supported platforms](https://opennmt.net/CTranslate2/installation.html).
