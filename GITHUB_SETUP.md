# GitHub Actions Auto-Video Setup (Simple Guide)

Bas **1 dafa** yeh 3 secrets add karo — uske baad GitHub se direct **Script** (ya **Title**) daal kar **direct `.mp4` video** banwao (**NO `.zip`!**).

## Step 1: Add 3 GitHub Secrets
Apne GitHub repo mein jao:
**Settings → Secrets and variables → Actions → New repository secret**

Yeh exact 3 naam add karo (apni local `.env` file se copy karo):
1. `CLOUDFLARE_ACCOUNT_ID`
2. `CLOUDFLARE_API_TOKEN`
3. `PIXABAY_API_KEY` *(optional backup for real photos)*

## Step 2: Run Workflow (Create a Video)
1. GitHub repo mein **Actions** tab kholo.
2. Left side par **Generate YouTube Video** par click karo.
3. **Run workflow** button dabao:
   - **Apni script hai?** Sirf **`script`** box mein paste karo (`title` khali chhor sakte ho!). System khud voice (`am_michael`) banata hai, exact duration measure karta hai, aur video render kar deta hai.
   - **Sirf title hai?** `script` khali chhoro, **`title`** daalo, aur **`target_minutes`** select karo (`1`, `5`, `8`, ya `10`). Cloudflare Llama 3.3 70B khud high-retention script likhega!

## Step 3: Download / Watch Direct MP4 (NO ZIP!)
Run complete hone par **Releases** tab (ya Job Summary ke link) mein jao:
- **`<video-name>.mp4`** — seedha 1-click direct `.mp4` download (**koi `.zip` nahi!**)
- **`thumbnail.png`** — dark cyan thumbnail
- **`script.txt`** — final cleaned spoken script
- **`shorts.md`** — 3 ready-to-cut Shorts timestamps & hooks

> **Direct GitHub par video play hogi?**
> - **Public repo:** Haan — Release page ke andar inline video player aa jata hai.
> - **Private repo:** GitHub security ki wajah se private page par inline embed nahi chalta, lekin direct `.mp4` asset click karte hi download/browser mein khul jata hai (**bina `.zip` ke**).
