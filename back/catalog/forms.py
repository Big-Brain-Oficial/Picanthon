from django import forms

from catalog.models import REVIEW_TEXT_MAX_LENGTH, Review


class ReviewForm(forms.ModelForm):
    class Meta:
        model = Review
        fields = ("text",)
        labels = {"text": "Tu reseña"}
        widgets = {"text": forms.Textarea(attrs={"rows": 3, "maxlength": REVIEW_TEXT_MAX_LENGTH})}

    def clean_text(self):
        text = (self.cleaned_data.get("text") or "").strip()
        if not text:
            raise forms.ValidationError("La reseña no puede estar vacía.")
        return text
