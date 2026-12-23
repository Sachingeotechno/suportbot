export type Lang = "en" | "hi";
export const T = {
  en: { placeholder: "Type your message…", send: "Send", typing: "Typing", checking: "Checking", copy: "Copy", copied: "Copied", image: "Save image",
        token: "Your token", error: "Sorry, something went wrong. Please try again.", offline: "This chat is not available right now.", close: "Close chat", agent: "Support team",
        talk: "Talk to us", end: "End call", live: "On call", connecting: "Connecting…", callEnded: "Call ended." },
  hi: { placeholder: "अपना संदेश लिखें…", send: "भेजें", typing: "लिख रहे हैं", checking: "जाँच रहे हैं", copy: "कॉपी", copied: "कॉपी हुआ", image: "इमेज सेव करें",
        token: "आपका टोकन", error: "माफ़ कीजिए, कुछ गड़बड़ हुई। फिर से कोशिश करें।", offline: "यह चैट अभी उपलब्ध नहीं है।", close: "चैट बंद करें", agent: "सहायता टीम",
        talk: "बात करें", end: "कॉल खत्म करें", live: "कॉल चालू", connecting: "जुड़ रहे हैं…", callEnded: "कॉल खत्म हुई।" },
} as const;
