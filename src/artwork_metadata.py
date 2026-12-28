"""Controlled artwork-only taxonomy. Never persist names or free-form user prompts."""
import re

CATEGORIES = {
    "nature": "Nature", "sports": "Sports", "human": "Human experience",
    "science": "Science", "philosophy": "Philosophy", "exploration": "Exploration & arts",
    "other": "Other",
}

# Every output label and tag is curated; the user's description is only matched in memory.
# Synonyms and overlapping groups make one image discoverable in several searches.
TOPICS = (
    ("sports", "Boxing", "boxing|boxer|punching bag|sparring|boxing gloves", "fitness discipline strength combat sport"),
    ("sports", "Cycling", "mountain biking|mountain bike|cycling|bicycle|biker", "bicycle outdoor endurance mountains sport"),
    ("sports", "Football", "soccer|football|soccer ball|football pitch", "soccer team ball stadium athletic sport"),
    ("sports", "Running", "running|runner|marathon|sprint|jogging|running track|athlete", "fitness endurance exercise discipline athletics"),
    ("sports", "Tennis", "tennis|tennis racket|tennis court", "racket ball court sport fitness"),
    ("sports", "Basketball", "basketball|basketball court|hoops", "ball team court athletic sport"),
    ("sports", "Climbing", "rock climbing|rock climber|climber|mountain climbing|bouldering", "adventure outdoor mountains strength endurance"),
    ("sports", "Swimming", "swimming|swimmer|swimming pool", "water fitness diving endurance athletics"),
    ("sports", "Rowing", "rowing|rower|sculling|paddling|kayaking|canoe", "water river fitness endurance outdoor"),
    ("sports", "Strength training", "weightlifting|weight lifting|gym|barbell|deadlift|bodybuilding|workout|fitness", "strength training fitness discipline exercise"),
    ("sports", "Baseball", "baseball|softball|baseball bat|baseball glove", "ball team field sport"),
    ("sports", "Golf", "golf|golf course|golfer|putting", "outdoor sport green focus"),
    ("sports", "Martial arts", "martial arts|karate|judo|taekwondo|wrestling|jiu jitsu", "discipline fitness combat sport strength"),
    ("sports", "Winter sports", "skiing|skis|snowboard|skating|hockey", "winter snow sports ice athletics"),
    ("nature", "Mountains", "mountain|mountains|peak|peaks|alpine|summit|hiking", "mountain landscape wilderness hiking adventure peace"),
    ("nature", "Ocean", "ocean|sea|wave|waves|coastline|seascape|beach|tide", "water coast maritime peace nature"),
    ("nature", "Forest", "forest|woods|pine|pines|trees|woodland|rainforest", "trees wilderness hiking green serenity"),
    ("nature", "Moonlight", "moon|moonlit|moonlight|full moon|lunar|night sky", "moon night sky silver nature peace"),
    ("nature", "Desert", "desert|dune|dunes|sand|sahara|arid", "landscape sand solitude wilderness nature"),
    ("nature", "Waterfall", "waterfall|waterfalls|cascade|creek|river|stream|lake|pond", "water landscape wilderness flow calm"),
    ("nature", "Storm", "storm|lightning|thunder|tempest|rain|clouds", "weather sky dramatic strength nature"),
    ("nature", "Wildflowers", "flower|flowers|blossom|blossoms|wildflower|spring|garden|rose|lotus", "plants growth renewal beauty nature"),
    ("nature", "Northern lights", "aurora|northern lights|aurora borealis|polar lights", "night sky stars winter wonder"),
    ("nature", "Sunrise and sunset", "sunrise|sunset|dawn|dusk|twilight|sunlight", "sky horizon warmth hope beginnings nature"),
    ("nature", "Wildlife", "animal|animals|wildlife|deer|bear|wolf|lion|tiger|elephant|fox|bird|eagle|owl|whale|dolphin", "wildlife animal wilderness nature"),
    ("nature", "Winter", "snow|snowy|winter|icicle|frost|snowfall", "winter cold snow serenity nature"),
    ("nature", "Earth and landscape", "landscape|valley|meadow|field|hills|prairie|canyon", "terrain mountains wilderness nature"),
    ("human", "Quiet reflection", "reading|reader|notebook|journaling|journal|reflection|contemplation|meditation|meditating|solitude|silence|lonely|peaceful", "reflection writing personal quiet introspection peace"),
    ("human", "Connection", "friendship|friend|friends|companion|companionship|embrace|hug|reunion|relationship|love|romance", "love connection companionship relationships human experience"),
    ("human", "Family", "family|parent|child|children|father|mother|motherly|grandmother|grandfather|generations", "family parenting togetherness generations care"),
    ("human", "Travel and change", "travel|traveler|train|railway|station|suitcase|journey|departure|arrival", "journey change beginnings travel experience"),
    ("human", "Resilience", "resilience|struggle|perseverance|courage|hope|grief|loss|healing|strength|overcome", "hope reflection resilience growth human experience"),
    ("human", "Everyday moments", "coffee|tea|cup|candle|window|home|morning|evening|daily|kitchen", "still life routine peaceful solitude home"),
    ("human", "City life", "city|street|streets|urban|cityscape|umbrella|skyscraper", "city travel solitude experience"),
    ("science", "Galaxies and stars", "galaxy|galaxies|nebula|star|stars|cosmos|universe|astronomy|constellation|outer space", "astronomy cosmos universe space stars"),
    ("science", "Microscopy", "microscope|microscopy|laboratory|scientist|cell|bacteria|microbe", "biology laboratory science discovery research"),
    ("science", "DNA and biology", "dna|genetics|genome|chromosome|biology|double helix|molecules", "biology genetics life research science"),
    ("science", "Robotics", "robot|robotics|robotic|robotic hand|android|artificial intelligence|ai|machine|technology", "technology engineering robot science innovation"),
    ("science", "Space exploration", "astronaut|spacecraft|spaceship|rocket|satellite|planet|spaceflight|space station", "space astronaut exploration science astronomy"),
    ("science", "Crystals", "crystal|crystals|snowflake|mineral|gemstones|crystal lattice", "geometry chemistry molecular structure science"),
    ("science", "Telescopes", "telescope|observatory|stargazing", "astronomy stars space universe discovery"),
    ("science", "Waves and mathematics", "wave interference|mathematics|math|equation|sine wave|geometry|fractal|frequency", "mathematics waves patterns physics science"),
    ("science", "Physics and particles", "particle|particles|physics|atom|atoms|quantum|electrons|chemistry|chemical", "science physics energy chemistry discovery"),
    ("science", "Engineering", "engineering|circuit board|circuitry|electronics|engine|mechanical|bridge", "technology design invention engineering science"),
    ("philosophy", "Classical thought", "philosopher|philosophy|stoic|stoicism|classical thinker|marble bust|statue", "philosophy history wisdom stoic reflection"),
    ("philosophy", "Ancient architecture", "ancient ruins|colonnade|columns|temple|ancient architecture|roman|greek", "history architecture classics philosophy"),
    ("philosophy", "Books and wisdom", "book|books|quill|library|candlelight|ancient manuscript", "reading study wisdom history philosophy"),
    ("philosophy", "Ink artwork", "ink brushstroke|sumi ink|ink wash|calligraphy|ink painting", "ink abstract art meditation philosophy"),
    ("philosophy", "Compass", "compass|navigation|map|direction", "journey purpose discovery philosophy travel"),
    ("philosophy", "Chess", "chess|chessboard|chess knight|chess pawn|chess pieces", "strategy focus thought games philosophy"),
    ("philosophy", "Labyrinth", "labyrinth|maze|spiral path", "journey choices reflection philosophy"),
    ("philosophy", "Tree of life", "olive tree|tree of life|roots|ancient tree", "nature resilience wisdom growth philosophy"),
    ("philosophy", "Threshold", "doorway|threshold|door|archway|new beginning", "choices transition change philosophy hope"),
    ("exploration", "Sailing", "sailboat|sailing|yacht|sailor|boat|maritime", "water ocean adventure exploration sea"),
    ("exploration", "Horses", "horse|horses|equestrian|horseback|stallion|riding", "animal wildlife freedom nature exploration"),
    ("exploration", "Surfing", "surf|surfing|surfer|surfboard", "ocean wave water sports adventure"),
    ("exploration", "Abstract sculpture", "abstract sculpture|abstraction|sculpture|sculptural|geometric sculpture", "abstract art geometry creative form"),
    ("exploration", "Painting and art", "painting|painter|artist|canvas|easel|watercolor|oil painting", "art creativity culture expression"),
    ("exploration", "Music and performance", "piano|guitar|violin|instrument|musician|concert|music|dancer|dancing|ballet", "music creativity performance arts"),
    ("exploration", "Adventure", "adventure|expedition|exploring|exploration|camping|tent|trail|backpack", "adventure travel outdoor wilderness journey"),
    ("exploration", "Culture and history", "culture|history|historical monument|historic|museum|pottery|ceramic|architecture", "art culture history heritage"),
    ("exploration", "Photography", "photography|photograph|camera|portrait|photographic", "photography visual art creativity"),
)


def classify(prompt, style):
    words = " " + " ".join(re.findall(r"[a-z0-9]+", prompt.casefold())) + " "
    hits = []
    for order, (category, title, candidates, tags) in enumerate(TOPICS):
        # Longest matching phrase wins ties; the remainder still contribute safe tags.
        terms = [title.casefold(), *candidates.casefold().split("|")]
        # The normalized phrase label correctly recognizes selected multiword subjects.
        matches = [len(term.split()) for term in terms if " " + term + " " in words]
        if matches:
            hits.append((max(matches), len(matches), -order, category, title, tags + " " + candidates.replace("|", " ")))
    hits.sort(reverse=True)
    if hits:
        _, _, _, category, title, tags = hits[0]
        vocabulary = f"{title} {CATEGORIES[category]} {tags} {style}"
        for _, _, _, extra_category, extra_title, extra_tags in hits[1:7]:
            vocabulary += f" {extra_title} {CATEGORIES[extra_category]} {extra_tags}"
    else:
        category, title, vocabulary = "other", "Original artwork", f"original artwork cover {style}"
    # Stable, bounded allowlisted words only. Never copy user text into a public field.
    tags = " ".join(dict.fromkeys(re.findall(r"[a-z0-9]+", vocabulary.casefold())))[:600]
    return title, category, tags


def search_terms(query):
    if not isinstance(query, str) or len(query) > 120:
        raise ValueError("Search must be 120 characters or fewer.")
    # Only literal alphanumeric terms are ever sent to PostgreSQL's tsquery parser.
    return " & ".join(word + ":*" for word in re.findall(r"[a-z0-9]+", query.casefold())[:10])
