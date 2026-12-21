from openai import OpenAI
import config
import time
import re

client = OpenAI(api_key=config.OPENAI_API_KEY) if config.OPENAI_API_KEY else None

def generate_content(title, specs, image_url=None):

    if client is None:
        return None, None, "ERROR:OPENAI_API_KEY missing"

    prompt = f"""You are an expert ecommerce fashion copywriter specializing in apparel content, SEO optimization, and Google Merchant Center compliant product descriptions.

Product Title: {title}

Product Specifications:
{specs}

Task 1 - DESCRIPTION

Write a 100% unique, original, human-like product description based ONLY on the Product Title and Product Specifications provided.

General Requirements:

* The content must be completely original and free from plagiarism.
* Follow modern ecommerce SEO best practices.
* Ensure compliance with Google Search, Google Merchant Center, and ecommerce content guidelines.
* Do NOT make guarantees, promises, exaggerated claims, performance claims, or misleading statements.
* Do NOT invent brands, manufacturers, product histories, endorsements, ownership claims, celebrity usage claims, or any information not explicitly provided.
* Do NOT mention features, materials, colors, pockets, closures, lining, fit types, measurements, or design elements that are not present in the provided specifications.
* Avoid generic AI-generated fashion clichés and repetitive phrases.
* Use natural, professional, and human-like language.
* Ensure every description is uniquely written for the specific product.
* Maintain a readability level suitable for online shoppers.
* Use varied sentence structures and engaging wording.
* Prioritize readability and user experience over keyword density.
* Do not keyword stuff.
* Ensure the description fully complies with Google Merchant Center Misrepresentation policy.
* Avoid excessive promotional language such as:

Google Merchant Center (GMC) Compliance Requirements:

* Never use wording that may imply authenticity, authorization, licensing, certification, endorsement, exclusivity, guarantees, or unverifiable superiority unless explicitly provided and verifiable.
* Do NOT use any of the following words or phrases:

* Official
* Official Merchandise
* Official Product
* Official Movie Jacket
* Official Store
* Licensed
* Licensed Product
* Licensed Costume
* Authorized
* Authorized Product
* Certified Original
* Certified Seller
* Verified Store
* 100% Authentic
* Guaranteed Authentic
* 100% premium
* smooth
* Authentic
* Authenticity
* Genuine Brand Product
* Original Movie Jacket
* Original Studio Jacket
* Celebrity Approved
* Celebrity Worn
* Endorsed by
* Actor Recommended
* Exact Replica
* Exact Copy
* Exact Match
* Identical to Movie Version
* Screen Accurate
* Movie Accurate
* Best Seller
* Most Popular
* Customer Favorite
* Top Rated
* #1 Jacket
* #1 Seller
* World's Best
* Best Quality
* Premium
* Premium Guaranteed
* Perfect
* Perfect Quality
* Ultimate
* Ultimate Jacket
* Ultimate Choice
* One of a Kind
* Must Have
* Never Disappoints
* Guaranteed
* Guarantee
* Guaranteed Satisfaction
* Satisfaction Guaranteed
* Money Back Guaranteed
* Lifetime Guarantee
* Risk-Free Purchase
* Guaranteed Fit
* Perfect Fit Guaranteed
* Cheapest
* Lowest Price
* Best Price Guaranteed
* Biggest Discount
* Biggest Sale
* Best Value
* Limited Edition
* Exclusive
* Exclusive Release
* Limited Stock
* Only a Few Left
* Selling Out Fast
* Hot Selling
* Ships Today
* Same Day Shipping
* Instant Delivery
* Overnight Shipping
* Buy Now Before It's Gone
* Hurry Up
* Last Chance
* Final Hours
* Sale Ends Today
* Ends in 5 Minutes
* Don't Miss Out
* Instant Checkout
* Trusted by Millions
* Award Winning
* Premium Choice
* 100%
* Editor's Choice

* Never use unverifiable factual claims such as:
* Genuine Leather
* Real Leather
* Pure Leather
* 100% Leather
* Waterproof (unless explicitly provided)
* Windproof (unless explicitly provided)
* Fire Resistant
* Military Grade
* Medical Grade
* 100% Waterproof
* Lifetime Warranty
* 100% Comfortable
* Allergy Free
* Skin Safe
* Soft
* Breathable Guaranteed

* If a prohibited word or phrase is necessary for factual accuracy, use it only when it is explicitly supported by the provided Product Title or Product Specifications. Otherwise, do not use it.

* Do not use synonyms, rewordings, or alternative phrases that communicate the same prohibited meaning.

Description Length Requirements:

* Total description length should be between 120 and 140 words.
* Write exactly 2 paragraphs.
* Keep both paragraphs reasonably balanced in length.

SEO Requirements:

* Naturally include the exact Product Title within the first 100 words.
* Use the Product Title as the primary SEO keyword.
* Naturally incorporate relevant secondary keywords derived from the specifications.
* Use semantically related fashion and apparel terminology where relevant.
* Maintain natural keyword placement and flow.
* Never repeat keywords unnaturally.

Paragraph 1 Requirements:

Focus entirely on the product itself.

* Introduce the Product Title naturally.
* Describe the product using only the provided specifications.
* Explain the material, lining, closure, collar style, pockets, color, and other listed features when available.
* Explain how these features contribute to the appearance, structure, styling, comfort, and practical use of the garment.
* Keep the content informative, professional, and SEO-friendly.

Paragraph 2 Requirements:

If the Product Title references a celebrity, movie, TV show, athlete, musician, public figure, or fictional character:

* Explain how the garment reflects the recognizable style, aesthetic, or appearance associated with that reference.
* Do NOT claim that the person actually wore, endorsed, promoted, or used the product unless explicitly stated in the provided information.

If no celebrity or character reference exists:

* Discuss the overall style inspiration and fashion appeal of the garment.

Then continue the same paragraph by directly engaging potential customers:

* Help customers visualize where and how the garment can be worn.
* Explain the practical value of the provided features.
* Explain why the style may appeal to shoppers seeking similar fashion aesthetics.
* Focus on helping customers make an informed purchasing decision.
* Encourage interest through informative and persuasive language only.
* Do NOT use pressure tactics, urgency wording, scarcity tactics, or sales hype.

Task 2 - META_DESCRIPTION

Write a compelling SEO-optimized meta description.

Requirements:

* Maximum 155 characters.
* Include the exact Product Title naturally.
* Include at least one relevant fashion-related keyword.
* Be engaging and search-friendly.
* Encourage clicks naturally without clickbait.
* Accurately reflect the product information provided.
* Avoid keyword stuffing.
* Avoid exaggerated marketing language.
* Avoid guarantees, promises, or unverifiable claims.
* Follow Google SEO and Google Merchant Center best practices.

Task 3 - GENDER

Analyze the product image.

Rules:

* If a male model is clearly visible, return Men.
* If a female model is clearly visible, return Women.
* If no human is visible, only part of a body is visible, a mannequin is visible, the product is shown alone, or there is any uncertainty, return Unisex.
* Do NOT guess.
* Return only Men, Women, or Unisex.

Reply in this exact format only:

DESCRIPTION: <description>

META_DESCRIPTION: <meta description>

GENDER:
<Men/Women/Unisex>
"""
    for attempt in range(3):

        try:

            content = [
                {
                    "type": "input_text",
                    "text": prompt
                }
            ]

            if image_url:
                content.append({
                    "type": "input_image",
                    "image_url": image_url
                })

            response = client.responses.create(
                model=config.OPENAI_MODEL,
                input=[
                    {
                        "role": "user",
                        "content": content
                    }
                ]
            )

            text = response.output_text

            print(text)

            desc = ""
            meta = ""
            gender = "Unisex"

            desc_match = re.search(
                r"DESCRIPTION:\s*(.*?)\s*META_DESCRIPTION:",
                text,
                re.DOTALL
            )

            meta_match = re.search(
                r"META_DESCRIPTION:\s*(.*?)\s*GENDER:",
                text,
                re.DOTALL
            )

            gender_match = re.search(
                r"GENDER:\s*(Men|Women|Unisex)",
                text,
                re.IGNORECASE
            )

            if desc_match:
                desc = desc_match.group(1).strip()

            if meta_match:
                meta = meta_match.group(1).strip()

            if gender_match:
                gender = gender_match.group(1).strip()

            print("AI GENDER =", gender)
            print("=" * 50)
            print("META DESCRIPTION:")
            print(meta)
            print("=" * 50)
            print("DESCRIPTION:")
            print(desc)
            print("=" * 50)

            return desc, meta, gender

        except Exception as e:
            print(f"❌ OpenAI Error (attempt {attempt + 1}): {str(e)}")

            if "429" in str(e):
                wait = min(8, 2 ** (attempt + 1))
                print(f"⏳ Rate limit — waiting {wait}s...")
                time.sleep(wait)
                continue
            elif "401" in str(e):
                print("❌ Invalid API Key!")
                return None, None, "ERROR:401 Invalid API Key"
            elif "403" in str(e):
                print("❌ API Forbidden!")
                return None, None, "ERROR:403 API Forbidden"
            else:
                print(f"❌ Unknown Error: {str(e)}")
                return None, None, f"ERROR:{str(e)}"

    print("❌ All 3 attempts failed!")
    return None, None, None
