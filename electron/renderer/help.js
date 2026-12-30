// Words for the Help button. Every page in navigate() needs an entry in HELP.pages, and
// scripts/check_help.py stops Claude and the tests when the app changed but this was not reviewed.
const HELP = {
  // The order a video goes through. "you" marks the steps where the app waits for the user.
  flow: [
    { name: "Idea", text: "Topic do ya apni script likho." },
    { name: "Script", text: "AI research karke script likhta hai, tutorial ki tarah: step by step, khush aur saaf awaaz me. Hindi ya Hinglish script ki bhasha ek baar aur sudhari jati hai. Apni script di ho to wahi use hoti hai." },
    { name: "AI video ya Facecam", text: "Yeh aap shuru me hi chunte ho. App beech me ruk kar nahi puchhti." },
    { name: "Look, music, clips", text: "App khud chunti hai, Library ki matching photo, clip aur music ke saath. Badalna ho to Edit voice, look and music dabao." },
    { name: "Video banta hai", text: "AI video: voice, graphics, music. Facecam: lambe pause cut, aapke sar ke peeche graphics, bade neon captions, full screen visuals, music. Sound effect sirf kuch cuts par, halka sa." },
    { name: "Copyright check", text: "Jis file ke rights confirm nahi hain, us par video ruk jata hai." },
    { name: "Approve", you: true, text: "Video dekho aur Approve dabao. Pipeline iske bina upload nahi karti." },
    { name: "Upload", text: "Video YouTube par jata hai. Default private hai." },
    { name: "Seekhna", text: "24 ghante aur 7 din baad views dekh kar app agle video ke liye lesson save karta hai." },
  ],
  formats: [
    { name: "AI video", steps: ["Topic ya script do, AI video chuno, shuru karo", "Pipeline page par video ka wait karo", "Look ya music pasand na aaye to Edit voice, look and music, phir Make it again"] },
    { name: "Facecam", steps: ["Open teleprompter dabao, camera on karo", "Blue shabd bolo, bole hue green hote hain. Peele box me pose aur awaaz ka tarika likha hai", "Stop, phir Use this take. Video pehle se hai to I already have the video"] },
  ],
  pages: {
    dashboard: { name: "Dashboard", what: "Poore studio ka short view.", steps: ["Needs your review me dekho kya aapka wait kar raha hai", "New video se naya video shuru karo", "Reconnect YouTube dikhe to dabao aur browser me sign in karo. Tab tak views aur upload band rehte hain", "System status me dekho kuch setup baaki to nahi"] },
    calendar: { name: "Calendar", what: "Kaunsa video kis din jayega.", steps: ["Din par click karo", "Checklist poori karo", "YouTube mode: video abhi private upload hota hai, time par public hota hai", "Local plan: sirf reminder, kuch upload nahi hota"] },
    planner: { name: "Planner", what: "Ek description se 1 hafte ya 1 mahine ke videos ka plan.", steps: ["Purana plan kholne ke liye uski row par kahin bhi click karo", "Naye plan ke 3 steps bharo: series kis baare me hai, kaise video, aur kab", "AI title aur topics likhta hai. Kisi dabbe ko daba kar badlo", "Start plan dabao. Har video apne din se pehle khud banta hai, app khuli honi chahiye", "Watch and approve dikhe to video dekho aur Approve karo. Tabhi YouTube par jata hai", "Pasand na aaye to dabbe me Make again, ya AI video aur Facecam ke beech Switch karo", "Late dikhe to naya time chuno. App khud late video publish nahi karti"] },
    library: { name: "Content library", what: "Aapke saare Shorts, videos, scripts aur PDF ek list me.", steps: ["Search ya filter karo", "Item kholo, dekho ya edit karo", "More > Send to Pipeline: app is script se video banati hai, copyright check karti hai aur aapke Approve ka wait karti hai"] },
    channel: { name: "Channel analytics", what: "YouTube channel ke views, roz ke naye views, top videos aur comments.", steps: ["Settings me Google connect karo", "Roz sync hone do, tabhi naye views ka graph bharega", "Tags se dekho kaunsa content chal raha hai"] },
    "channel-profile": { name: "Channel profile", what: "Banner, description aur keywords sudharna.", steps: ["Channel sync karo", "Score aur suggestions dekho", "Naya banner ya text banao, phir YouTube par bhejo"] },
    comments: { name: "Comments", what: "Channel ke videos par aaye comments.", steps: ["Comments padho aur agle video ke idea nikalo"] },
    trends: { name: "Trending & search", what: "YouTube par abhi kya chal raha hai.", steps: ["Topic search karo", "Is par video banao dabao to uska topic New video me bhar jata hai", "Sign in to YouTube again dikhe to Reconnect YouTube dabao. Har hafte aaye to Google Cloud Console me app ko Publish karo"] },
    strategy: { name: "Strategy", what: "App ko batao aap kiske liye video banate ho.", steps: ["Niche aur audience bharo", "Video ideas dekho", "Is par video banao dabao to idea New video me bhar jata hai"] },
    pipeline: { name: "Pipeline", what: "Script se bane videos, idea se upload tak.", steps: ["New video dabao aur naya video shuru karo", "Aapka kaam baaki dabao to sirf wo video dikhte hain jo aapka wait kar rahe hain", "Facecam me Record or upload dabao", "Video ready ho to dekho aur Approve karo", "Fail ho to reason padho aur Retry dabao", "Delete se video list se hat jata hai. More me upload, copyright check, folder kholna aur files ke saath delete hai"] },
    create: { name: "New video", what: "Naya video shuru karna.", steps: ["AI video ya Facecam chuno", "Topic likho aur bhasha chuno. Topic nahi hai to Idea do dabao, phir Is par video banao", "Apni script ho to I have my own script dabao", "Make my video ya Write my script dabao. Aage ka kaam Pipeline page par dikhta hai"] },
    director: { name: "Edit voice, look and music", what: "Optional page: ek video ka look, awaaz, music aur files badalna.", steps: ["Sab kuch pehle se chuna hai. Jo chaho badlo", "Script ya format (AI video / Facecam) bhi yahan badal sakte ho", "AI video: Make my video. Facecam: Open teleprompter"] },
    "record-session": { name: "Teleprompter", what: "Aap padhte ho, app record karta hai.", steps: ["Follow my voice me apni bhasha chuno. Pehli baar voice model download hota hai (36 se 103 MB)", "Enable camera & mic, phir Start recording. 3-2-1 ke baad shuru", "Blue shabd bolo. Jo bol diya wo green ho jata hai. Aap ruke to line bhi rukti hai", "Arrow down = agli line, arrow up = pichhli", "Stop ke baad Pauses to cut list dekho. Jo pause rakhna hai uska tick hatao, phir Use this take", "Follow my voice Off ho to line timer se badhti hai. Speed slider se badlo, P = pause"] },
    "script-detail": { name: "Script details", what: "Ek script ki saari detail: scenes, voice, thumbnail, SEO aur upload.", steps: ["Script ya files badlo", "Video tab: Make it again (AI) ya Record again (facecam) se video dobara banao", "AI se facecam (ya ulta) chahiye to Make it ... instead dabao", "Title, description aur tags check karo"] },
    assets: { name: "Asset library", what: "Aapka music, B-roll, photo aur face clip.", steps: ["File add karo aur tags likho, jaise chart, market", "Rights confirm karo, warna copyright check video rok dega", "Tags script se match hue to app file khud select karti hai"] },
    files: { name: "My files", what: "App ki banayi sab files aapke computer ke ek folder me.", steps: ["File kholo ya folder dekho"] },
    jobs: { name: "Background jobs", what: "Peeche chal raha kaam: render, sync, upload.", steps: ["Status dekho", "Pause, cancel ya retry karo"] },
    settings: { name: "Settings", what: "App ka setup.", steps: ["Local AI (Ollama) on karo", "HyperFrames folder do, AI video ke liye zaroori", "Voice aur language chuno", "Apni voice: Voices > My voice me naam likho, Record dabao, 1-2 minute apne video jaisa bolo, Save my voice, phir Use as default", "YouTube upload ke liye Google connect karo", "Share pack: Export pack se chune hue assets aur scripts ek .zip me bhejo; Import pack se kisi ka .zip add karo (kuch replace nahi hota). Imported files ke rights Asset library me khud confirm karo"] },
  },
  needs: [
    ["AI video", "HyperFrames, Google Chrome, FFmpeg. Natural voice (Chatterbox) ke liye ek baar make voice (~3 GB), na ho to Microsoft Edge voice"],
    ["Facecam", "Camera, mic, FFmpeg. Awaaz follow karne ke liye pehli baar internet. Animated visuals ke liye HyperFrames, na ho to poora video aapka chehra. Aapko background se kaatne ke liye pehli baar 26 MB model download hota hai, na ho to sab text aapke aage rehta hai"],
    ["Achhi script aur ideas", "Ollama ya cloud AI key"],
    ["YouTube upload", "Google connect"],
    ["Apni voice", "Mic aur make voice. Aawaz isi Mac par banti hai, kuch upload nahi hota"],
  ],
  faq: [
    ["Pichhle page par kaise jaun?", "Upar Back dabao. Uske paas likha rasta, jaise Pipeline > video ka naam, bhi dabaya ja sakta hai."],
    ["Har video same dikhega?", "Style ek jaisa, scene alag. Default look Neon marker hai (neon captions, highlight kiye notes, badalte background). Tutorial ko 3D tutorial look milta hai, aur kisi bhi video me jo line Step one, Step two bolti hai wo 3D me banti hai. Tempo red, Glow green aur baaki looks Edit voice, look and music me khud chun sakte ho."],
    ["File nahi hai to?", "AI video me us line par animated graphics aate hain. Facecam me aap screen par rehte ho."],
    ["Video ruk gaya, kya karun?", "Pipeline page par reason likha hota hai. Aksar recording, rights ya approval baaki hota hai. Mac par 3 GB se kam jagah ho to video shuru nahi hota."],
    ["AI on nahi hai to?", "Script likhne ke liye AI chahiye. Apni script do to app simple rules se plan bana deti hai."],
  ],
};
