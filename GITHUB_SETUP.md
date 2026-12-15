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
- **Full script hai (recommended — 0% cut-off!):**
  1. GitHub repo mein **`scripts/current.txt`** kholo aur **Edit (pencil icon)** dabao.
  2. Puri script paste karo (chahe 8 min / 1,500+ words — koi character limit nahi!) aur **Commit changes** dabao.
  3. **Actions → Generate YouTube Video → Run workflow** dabao (**`script` box khali chhoro!**).
- **Chhoti test script (<900 chars) hai?** `script` box mein paste karke seedha run kar sakte ho *(GitHub ka single-line box lambi scripts ~1,000 chars par kaat deta hai — full script hamesha `scripts/current.txt` mein daalo!)*.
- **Sirf title hai?** `scripts/current.txt` mein sirf `#` comment lines rakho, `script` khali chhoro, **`title`** daalo, aur **`target_minutes`** select karo (`1`, `5`, `8`, ya `10`). Cloudflare Llama 3.3 70B khud script likhega!

## Step 3: Download / Watch Direct MP4 (NO ZIP!)
Run complete hone par **Releases** tab (ya Job Summary ke link) mein jao:
- **`<video-name>.mp4`** — seedha 1-click direct `.mp4` download (**koi `.zip` nahi!**)
- **`thumbnail.png`** — dark cyan thumbnail
- **`script.txt`** — final cleaned spoken script
- **`shorts.md`** — 3 ready-to-cut Shorts timestamps & hooks

> **Direct GitHub par video play hogi?**
> - **Public repo:** Haan — Release page ke andar inline video player aa jata hai.
> - **Private repo:** GitHub security ki wajah se private page par inline embed nahi chalta, lekin direct `.mp4` asset click karte hi download/browser mein khul jata hai (**bina `.zip` ke**).
