// Words for the Help button. Every page in navigate() needs an entry in HELP.pages, and
// scripts/check_help.py stops Claude and the tests when the app changed but this was not reviewed.
const HELP = {
  // The order a video goes through. "you" marks the steps where the app waits for the user.
  flow: [
    { name: "Idea", text: "Topic do, apni script likho, ya YouTube link do." },
    { name: "Script", text: "AI research karke script likhta hai, tutorial ki tarah: step by step, khush aur saaf awaaz me. Apni script di ho to wahi use hoti hai." },
    { name: "AI video ya Facecam?", you: true, text: "Director script padh kar ek option suggest karta hai. Final choice aapki." },
    { name: "Files check", you: true, text: "Library ki matching photo, clip aur music pehle se select hote hain. Kuch missing ho to add karo, ya chhod do." },
    { name: "Video banta hai", text: "AI video: voice, graphics, music. Facecam: lambe pause cut, zoom aur animated visuals, uchhalte captions, aapke peeche bada keyword aur star, chehre ke tukde, flash, music, whoosh." },
    { name: "Copyright check", text: "Jis file ke rights confirm nahi hain, us par video ruk jata hai." },
    { name: "Approve", you: true, text: "Video dekho aur Approve dabao. Pipeline iske bina upload nahi karti. Video dobara banaya to phir se approve karna hoga." },
    { name: "Upload", text: "Video YouTube par jata hai. Default private hai." },
    { name: "Seekhna", text: "24 ghante aur 7 din baad views dekh kar app agle video ke liye lesson save karta hai." },
  ],
  formats: [
    { name: "AI video", steps: ["Look, voice, music aur files check karo", "Make my video dabao", "Pipeline page par video ka wait karo"] },
    { name: "Facecam", steps: ["Open teleprompter dabao, camera on karo", "Blue shabd bolo, bole hue green hote hain. Peele box me pose aur awaaz ka tarika likha hai", "Stop, phir Use this take. Video pehle se hai to I already have the video"] },
  ],
  pages: {
    dashboard: { name: "Dashboard", what: "Poore studio ka short view.", steps: ["Needs your review me dekho kya aapka wait kar raha hai", "New video se naya video shuru karo", "System status me dekho kuch setup baaki to nahi"] },
    calendar: { name: "Calendar", what: "Kaunsa video kis din jayega.", steps: ["Din par click karo", "Checklist poori karo", "YouTube mode: video abhi private upload hota hai, time par public hota hai", "Local plan: sirf reminder, kuch upload nahi hota"] },
    planner: { name: "Planner", what: "Ek description se 1 hafte ya 1 mahine ke videos ka plan.", steps: ["Likho kya banana hai, start date, roz kitne video aur format chuno. Ek se zyada channel jude hain to channel bhi chuno", "AI title aur topics likhta hai. Kisi dabbe ko daba kar badlo", "Start plan dabao. Har video apne din se pehle khud banta hai, app khuli honi chahiye", "Watch and approve dikhe to video dekho aur Approve karo. Tabhi YouTube par jata hai", "Pasand na aaye to dabbe me Make again, ya AI video aur Facecam ke beech Switch karo", "Late dikhe to naya time chuno. App khud late video publish nahi karti", "Full videos a week: har hafte itne video 16:9 lambe bante hain, baaki Shorts", "Repeat on karo to plan khatam hone se pehle agla plan khud ban kar chalu ho jata hai", "Auto-publish on karo to video bina aapke dekhe public hota hai. Copyright check tab bhi hota hai. Dhyan se on karo"] },
    library: { name: "Content library", what: "Aapke saare Shorts, videos, scripts aur PDF ek list me.", steps: ["Search ya filter karo", "Item kholo, dekho ya edit karo"] },
    channel: { name: "Channel analytics", what: "YouTube channel ke views, top videos aur comments.", steps: ["Settings me Google connect karo", "Tags se dekho kaunsa content chal raha hai", "Watch time and growth me watch time, naye subscribers, viewers kahan se aaye aur top videos dekho. Upar se period badlo", "Yahan error aaye to Google Cloud me YouTube Analytics API on karo"] },
    "channel-profile": { name: "Channel profile", what: "Banner, description aur keywords sudharna.", steps: ["Channel sync karo", "Score aur suggestions dekho", "Naya banner ya text banao, phir YouTube par bhejo"] },
    comments: { name: "Comments", what: "Channel ke videos par aaye comments.", steps: ["Comments padho aur agle video ke idea nikalo"] },
    "url-video": { name: "Video from URL", what: "Lambe video se kai Shorts, parts ya naya video.", steps: ["Poora link daalo, https:// ke saath, ya Choose file se apne computer ka video chuno", "Shorts by topic: AI poora video samajh kar har topic ka alag Short banata hai. Length aur kitne Shorts chahiye chuno", "Split into parts: bina AI ke, minutes ya chapters se kaatta hai", "Remake full video: naya script, nayi voice, naya 16:9 video", "Har video Content library me alag aata hai. Publish se pehle har ek ko dekho", "Dusre ka video ho to uske rights ka dhyan rakho"] },
    trends: { name: "Trending & search", what: "YouTube par abhi kya chal raha hai.", steps: ["Topic search karo", "Pasand ka video seedha idea ya script me bhejo"] },
    strategy: { name: "Strategy", what: "App ko batao aap kiske liye video banate ho.", steps: ["Niche aur audience bharo", "Niches for news tick karo ya apni RSS link daalo. Is hafte ki news se bhi ideas aur plan bante hain", "Video ideas dekho", "Pasand ka idea pipeline me bhejo"] },
    pipeline: { name: "Pipeline", what: "Har video idea se upload tak yahan dikhta hai.", steps: ["New video se shuru karo", "Apni script do to Make a me Short (9:16) ya Full video (16:9) chuno. Full video seedha banna shuru hota hai, Director nahi khulta", "Choose AI or Facecam dikhe to Director kholo", "Video ready ho to dekho aur Approve karo", "Fail ho to reason padho aur Retry dabao"] },
    director: { name: "Director", what: "Script padh kar video ka poora plan banata hai.", steps: ["Script check karo, chaho to badlo", "AI video ya Facecam chuno", "Look, style, music aur files pehle se chune hain. Jo chaho badlo", "AI video: Make my video. Facecam: Open teleprompter"] },
    "record-session": { name: "Teleprompter", what: "Aap padhte ho, app record karta hai.", steps: ["Follow my voice me apni bhasha chuno. Pehli baar voice model download hota hai (36 se 103 MB)", "Enable camera & mic, phir Start recording. 3-2-1 ke baad shuru", "Blue shabd bolo. Jo bol diya wo green ho jata hai. Aap ruke to line bhi rukti hai", "Arrow down = agli line, arrow up = pichhli", "Stop ke baad Pauses to cut list dekho. Jo pause rakhna hai uska tick hatao, phir Use this take", "Follow my voice Off ho to line timer se badhti hai. Speed slider se badlo, P = pause"] },
    "script-detail": { name: "Script details", what: "Ek script ki saari detail: scenes, voice, thumbnail, SEO aur upload.", steps: ["Script ya files badlo", "Create tab: Make it again (AI) ya Record again (facecam) se video dobara banao", "AI se facecam (ya ulta) chahiye to Make it ... instead dabao, Director khulta hai", "Title, description aur tags check karo", "Publish me channel chuno (ek se zyada jude hain to). Upload ke baad channel nahi badalta", "Upload se pehle copyright check khud chalta hai. Kuch galat ho to upload ruk jata hai", "Re-upload YouTube par doosri copy banata hai, isliye pehle poochta hai"] },
    assets: { name: "Asset library", what: "Aapka music, B-roll, photo aur face clip.", steps: ["File add karo aur tags likho, jaise chart, market", "Rights confirm karo, warna copyright check video rok dega", "Tags script se match hue to Director file khud select karta hai"] },
    files: { name: "My files", what: "App ki banayi sab files aapke computer ke ek folder me.", steps: ["File kholo ya folder dekho"] },
    jobs: { name: "Background jobs", what: "Peeche chal raha kaam: render, sync, upload.", steps: ["Status dekho", "Pause, cancel ya retry karo"] },
    settings: { name: "Settings", what: "App ka setup.", steps: ["Local AI (Ollama) on karo", "HyperFrames folder do, AI video ke liye zaroori", "Voice aur language chuno", "Apni voice: Voices > My voice me naam likho, Record dabao, 1-2 minute apne video jaisa bolo, Save my voice, phir Use as default", "YouTube upload ke liye Google connect karo", "Advanced me: Speech recognition (Hindi ke liye Small ya bada chuno, pehli baar download hota hai), uploads ki YouTube category, aur Remove se saved key hatao", "Pexels ya Pixabay key (free) daalo to full video me stock footage aata hai. Script se bane search words unko jaate hain", "Share pack: Export pack se chune hue assets aur scripts ek .zip me bhejo; Import pack se kisi ka .zip add karo (kuch replace nahi hota). Imported files ke rights Asset library me khud confirm karo"] },
  },
  needs: [
    ["AI video", "HyperFrames, Google Chrome, FFmpeg. Natural voice (Chatterbox) ke liye ek baar make voice (~3 GB), na ho to Microsoft Edge voice"],
    ["Facecam", "Camera, mic, FFmpeg. Awaaz follow karne ke liye pehli baar internet. Animated visuals ke liye HyperFrames, na ho to poora video aapka chehra. Aapko background se kaatne ke liye pehli baar 26 MB model download hota hai, na ho to sab text aapke aage rehta hai"],
    ["Full video (16:9)", "FFmpeg. Har line par pehle aapki matching B-roll, phir stock footage (Pexels ya Pixabay key), warna AI image"],
    ["Achhi script aur ideas", "Ollama ya cloud AI key"],
    ["YouTube upload aur analytics", "Google connect. Watch time ke liye YouTube Analytics API bhi on karo"],
    ["Apni voice", "Mic aur make voice. Aawaz isi Mac par banti hai, kuch upload nahi hota"],
  ],
  faq: [
    ["Har video same dikhega?", "Nahi. Look topic ke hisaab se chunta hai aur pichhle videos se alag rakhta hai. Tempo red (flash, star, bada text) aur Glow green (typing text, glow) bhi hain. Chaho to khud badlo."],
    ["File nahi hai to?", "AI video me us line par animated graphics aate hain. Facecam me aap screen par rehte ho."],
    ["Video ruk gaya, kya karun?", "Pipeline page par reason likha hota hai. Aksar choice, rights ya approval baaki hota hai."],
    ["AI on nahi hai to?", "Script likhne ke liye AI chahiye. Apni script do to Director simple rules se plan bana deta hai."],
  ],
};
