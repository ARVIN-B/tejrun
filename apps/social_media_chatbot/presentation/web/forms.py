from django import forms
from django.conf import settings
from django.core.validators import URLValidator
from apps.agents.models import Chatbot


class ChatbotForm(forms.ModelForm):
    platform_api_key = forms.CharField(
        label="کلید اتصال پلتفرم",
        required=False,
        strip=True,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="در ویرایش خالی بماند تا کلید ذخیره‌شده حفظ شود.",
    )
    knowledge_file = forms.FileField(
        label="فایل دانش متنی (اختیاری)",
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": ".md,.txt,text/markdown,text/plain"}),
    )

    class Meta:
        model = Chatbot
        fields = (
            "name",
            "social_media",
            "brand_name",
            "system_prompt",
            "website_url",
        )
        labels = {
            "name": "نام بات",
            "social_media": "پلتفرم",
            "brand_name": "نام برند",
            "system_prompt": "پرامپت بات",
            "website_url": "آدرس سایت (اختیاری)",
        }
        help_texts = {
            "system_prompt": (
                "اختیاری؛ فقط دستورهای ویژهٔ همین کسب‌وکار را بنویس. "
                "اگر خالی باشد، بات از نام و دانش خودش استفاده می‌کند و صنعتی را از پیش فرض نمی‌گیرد."
            ),
        }
        widgets = {
            "system_prompt": forms.Textarea(attrs={"rows": 6}),
            "website_url": forms.URLInput(attrs={"dir": "ltr"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.initial["social_media"] = "telegram"
        self.fields["social_media"].choices = Chatbot.SOCIAL_MEDIA_CHOICES
        if self.instance.pk:
            self.fields["social_media"].disabled = True
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def clean_platform_api_key(self):
        value = self.cleaned_data.get("platform_api_key", "")
        return value

    def clean_website_url(self):
        value = self.cleaned_data.get("website_url", "").strip()
        if value:
            URLValidator(schemes=("https",))(value)
        return value

    def clean_knowledge_file(self):
        uploaded = self.cleaned_data.get("knowledge_file")
        if uploaded:
            if not uploaded.name.lower().endswith((".md", ".txt")):
                raise forms.ValidationError("فقط فایل متنی با پسوند .md یا .txt پذیرفته می‌شود.")
            if uploaded.size > 5 * 1024 * 1024:
                raise forms.ValidationError("حجم فایل متنی نباید بیشتر از ۵ مگابایت باشد.")
            try:
                content = uploaded.read().decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise forms.ValidationError("فایل باید متن UTF-8 باشد.") from exc
            finally:
                uploaded.seek(0)
            if not content.strip():
                raise forms.ValidationError("فایل دانش نباید خالی باشد.")
        return uploaded

    def clean(self):
        cleaned = super().clean()
        platform = cleaned.get("social_media")
        if platform == "telegram":
            token = cleaned.get("platform_api_key")
            if not token and not self.instance.platform_api_key:
                self.add_error("platform_api_key", "توکن Telegram Bot الزامی است.")
        elif platform == "whatsapp":
            if not settings.SOCIAL_MEDIA_CHATBOT_EVOLUTION_API_KEY:
                self.add_error(None, "کلید سراسری Evolution باید در env اختصاصی سرور تنظیم شود.")
            if not settings.SOCIAL_MEDIA_CHATBOT_PUBLIC_BASE_URL:
                self.add_error(None, "آدرس عمومی HTTPS برای webhook باید در env اختصاصی تنظیم شود.")
        if platform == "telegram" and not settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_CONFIGURED:
            self.add_error(
                None,
                "برای بات تلگرام، زنجیرهٔ مدل‌های اصلی OpenRouter باید کامل باشد.",
            )
        elif not (
            settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_CONFIGURED
            or settings.SOCIAL_MEDIA_CHATBOT_LLM_FALLBACK_CONFIGURED
        ):
            self.add_error(
                None,
                "حداقل یک زنجیرهٔ مدل اصلی یا مدل پشتیبان نهایی باید در env اختصاصی تنظیم شود.",
            )
        if cleaned.get("website_url") and not all((
            settings.SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_BASE_URL,
            settings.SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_API_KEY,
        )):
            self.add_error(None, "آدرس و کلید Business Discovery باید در env اختصاصی Social Chatbot تنظیم شود.")
        if not settings.SOCIAL_MEDIA_CHATBOT_ENCRYPTION_KEY:
            self.add_error(None, "کلید رمزگذاری بات‌ها را در SOCIAL_MEDIA_CHATBOT_ENCRYPTION_KEY تنظیم کن.")
        return cleaned

    def save(self, commit=True):
        chatbot = super().save(commit=False)
        platform_api_key = self.cleaned_data.get("platform_api_key")
        if chatbot.social_media == "telegram":
            if platform_api_key:
                chatbot.platform_api_key = platform_api_key
            chatbot.telegram_bot_token = chatbot.platform_api_key
        chatbot.model = settings.SOCIAL_MEDIA_CHATBOT_DEFAULT_MODEL
        chatbot.base_url = settings.SOCIAL_MEDIA_CHATBOT_DEFAULT_BASE_URL
        upload = self.cleaned_data.get("knowledge_file")
        if upload:
            chatbot.knowledge_markdown = upload.read().decode("utf-8-sig")
            chatbot.knowledge_filename = upload.name[:255]
        if commit:
            chatbot.save()
            self.save_m2m()
        return chatbot
