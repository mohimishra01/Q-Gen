#for auth and rbac
from fastapi import FastAPI,Depends,HTTPException
from fastapi import Form, File, UploadFile
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from typing import Optional,List,Literal

#for jwt creation and password hashing
from jose import jwt, JWTError
from datetime import datetime, timedelta, timezone
from passlib.context import CryptContext

#for database integration
from sqlalchemy.orm import Session
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError  # duplicate emaail and contact

# to load used signing algo(signature) & secret_key for jwt token creation from.env
import os
from dotenv import load_dotenv
load_dotenv()

# rate limiting library, database and pacakages
from fastapi import Request                                    #Gives slowapi access to the incoming HTTP request object
from fastapi.responses import JSONResponse                     # to return json response from custom 429 error handler
from slowapi.errors import RateLimitExceeded                   # rate limit exception thrown to handler
from rate_limiter import sliding_limiter, fixed_limiter, global_limiter,get_user_key, get_global_key    # Redis limiters (slinding and fixed window)        
from slowapi.middleware import SlowAPIASGIMiddleware           # imports slowapi asgi middleware that intercepts  every incoming request

#user_created_files import
import ai_engine
import dtos
import models
from database import engine, SessionLocal


#this line, models.py ki saari tables DB me create kar deti hai.
models.Base.metadata.create_all(bind=engine) 

#creating instance

app = FastAPI()


#---------RATE LIMITING-------------------

app.state.limiter = global_limiter  # attaches app wide limiter to the fastapi app.
app.add_middleware(SlowAPIASGIMiddleware)

#custom error (429) handler
@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(_request: Request, exc: RateLimitExceeded):
    body = dtos.ErrorResponse(detail=f"Too many requests. Please wait and try again.")
    return JSONResponse(status_code=429, content=body.model_dump())


# --- JWT & Auth Config ------------------
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = os.getenv("ALGORITHM")
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_schema = OAuth2PasswordBearer(tokenUrl="login")


def hash_password(password: str):
    return pwd_context.hash(password)

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def create_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=30)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

# ==========================================
# DEPENDENCIES
# ==========================================

# 1.API endpoints ko DB connection dene ke liye
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

#  2.VERIFY TOKEN (authentication)
def verification(request: Request, token: str = Depends(oauth2_schema)):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        request.state.user_id = payload.get("user_id")  # 2. Save user_id on request.state
        return payload  # Ab sirf username nahi, pura payload bhejenge (jisme role bhi hai)
    except JWTError:
        raise HTTPException(status_code=401, detail="Unauthorized access")

# 3.ROLE BASED ACCESS: TEACHER
def require_teacher(current_user: dict = Depends(verification)):
    if current_user.get("role") != "teacher":
        raise HTTPException(status_code=403, detail="Access denied: Teachers only")
    return current_user

# 4.ROLE BASED ACCESS: STUDENT 
def require_student(current_user: dict = Depends(verification)):
    if current_user.get("role") != "student":
        raise HTTPException(status_code=403, detail="Access denied: Students only")
    return current_user

#5. authentication :-return teacher object
def get_current_teacher_profile(current_user: dict = Depends(require_teacher), db: Session = Depends(get_db)):
    teacher = db.query(models.Teacher).filter(models.Teacher.user_id == current_user.get("user_id")).first()
    if not teacher:
        raise HTTPException(status_code=403, detail="Complete profile first.")
    return teacher

# 6. Authentication :-returns student object
def get_current_student_profile(current_user: dict = Depends(require_student), db: Session = Depends(get_db)):
    student = db.query(models.Student).filter(models.Student.user_id == current_user.get("user_id")).first()
    if not student:
        raise HTTPException(status_code=403, detail="Complete profile first.")
    return student

# 7.RBAC for generating the quiz preview ("/generate_preview")---
def teacher_batch_ownership(          
    batch_id: int = Form(...),
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db)
):
    teacher = db.query(models.Teacher).filter(models.Teacher.user_id == current_user.get("user_id")).first()
    if not teacher:
        raise HTTPException(status_code=403, detail="Complete profile first")

    authority= db.query(models.TeacherBatch).filter_by(teacher_id=teacher.id, batch_id=batch_id).first()
    if not authority:
        raise HTTPException(status_code=403, detail="You are not assigned to this batch")
   
    return teacher  # Returns the SQLAlchemy Teacher object directly to endpoints.

# 8.RBAC for saving quiz and access leaderboard( "/save_quiz" & "/quiz/{quiz_id}/leaderboard")---
def teacher_BatchAndQuiz_ownership(          
    quiz_id: Optional[int] = None,
    quiz_to_save: Optional[dtos.QuizSaveSchema] = None,
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db)
):
    teacher = db.query(models.Teacher).filter(models.Teacher.user_id == current_user.get("user_id")).first()
    if not teacher:
        raise HTTPException(status_code=403, detail="Complete profile first")

    # Handles GET /quiz/{quiz_id}/leaderboard
    if quiz_id is not None:
        if not db.query(models.Quiz).filter_by(id=quiz_id, teacher_id=teacher.id).first():
            raise HTTPException(status_code=403, detail="You do not own this quiz")

    # Handles POST /save_quiz
    if quiz_to_save is not None:
        if not db.query(models.TeacherBatch).filter_by(teacher_id=teacher.id, batch_id=quiz_to_save.batch_id).first():
            raise HTTPException(status_code=403, detail="You are not assigned to this batch")

    return teacher

# 9. RBAC: STUDENT (Checks if Quiz belongs to Student's Batch) ---
def check_student_authority(
    quiz_id: Optional[int] = None,                  # Grabs {quiz_id} from URL in GET /quiz/{quiz_id}
    submission: Optional[dtos.QuizSubmit] = None,   # Grabs JSON body in POST /submit-quiz
    current_user: dict = Depends(require_student),  # Chains Role Check + JWT Verification!
    db: Session = Depends(get_db)
):
    student = db.query(models.Student).filter(models.Student.user_id == current_user.get("user_id")).first()
    if not student:
        raise HTTPException(status_code=403, detail="Complete your student profile first")

    target_quiz_id = submission.quiz_id if submission else quiz_id
    quiz = db.query(models.Quiz).filter(models.Quiz.id == target_quiz_id).first()
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found")

    if quiz.batch_id != student.batch_id:
        raise HTTPException(status_code=403, detail="This quiz does not belong to your batch")

    return student  # Returns the SQLAlchemy Student object directly to endpoints

# ==========================================
# SHARED APIs
# ==========================================

# 1. REGISTER API (Naya user banayega)
@app.post("/register") #fastapi path operation decorater
@fixed_limiter.limit("60/minute;300/hour", key_func=get_global_key)
def register(request:Request, user: dtos.NewUser, db: Session = Depends(get_db)):
    
    # Check agar user pehle se hai
    existing_user = db.query(models.User).filter(models.User.username == user.username).first()
    if existing_user:
        raise HTTPException(status_code=409, detail="Username already registered")
    
    # Password hash karo aur DB me save karo
    hashed_pwd = hash_password(user.password)
    new_user = models.User(username=user.username, hashed_password=hashed_pwd, role=user.role)
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    return {"message": "User created successfully", "username": new_user.username, "role": new_user.role}

# 2. LOGIN API (Real DB se check karega)
@app.post("/login")
@sliding_limiter.limit("600/minute", key_func=get_global_key)
def login(request:Request, form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    # Fake DB ki jagah ab real DB me user dhoondho
    user = db.query(models.User).filter(models.User.username == form_data.username).first()

    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    
    # Token me username ke sath 'role' bhi daal do RBAC ke liye!
    token = create_token({"sub": user.username,"role": user.role, "user_id": user.id})

    return {"access_token": token, "token_type": "bearer",}


# ==========================================
# TEACHER APIs
# ==========================================

# 1.1 teacher profile data saving in db
@app.post("/teacher/complete_profile")
@fixed_limiter.limit("5/hour")
def teacher_complete_profile(
    request:Request,
    profile: dtos.TeacherProfileCreate, 
    current_user: dict = Depends(require_teacher), 
    db: Session = Depends(get_db)):
   
    user_id=current_user.get("user_id")
    existing_teacher = db.query(models.Teacher).filter(models.Teacher.user_id == user_id).first()
    if existing_teacher:
        raise HTTPException(status_code=409, detail="Profile already exists!")

    # 2. Create the domain record linking to the auth user_id
    new_teacher = models.Teacher(
        user_id=user_id,
        teacher_name=profile.teacher_name,
        email=profile.email,
        contact=profile.contact,
        department=profile.department
    )
    
    db.add(new_teacher)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That email or contact number is already in use")
    
    return {"message": "Profile completed successfully!"}


#1.2 checking the completion of teacher profile before providing other services
@app.get("/teacher/check_profile")
@fixed_limiter.shared_limit("120/minute", scope="reads")  # scopre to create a shared pointer for multiple routes with same scope
def teacher_check_profile(request:Request, current_user: dict = Depends(require_teacher), db: Session = Depends(get_db)):
   
    # Check if a student record exists for this user_id
    teacher = db.query(models.Teacher).filter(models.Teacher.user_id == current_user.get("user_id")).first()
    return {"profile_completed": teacher is not None}


#1.3 to provide profile data to teacher on request
@app.get("/teacher/me", response_model=dtos.TeacherProfileOut)
@fixed_limiter.shared_limit("120/minute", scope="reads")
def get_teacher_profile(request:Request, teacher: models.Teacher = Depends(get_current_teacher_profile), db: Session = Depends(get_db)):

    # Return the data (FastAPI automatically converts this to JSON)
    return {
        "name": teacher.teacher_name,
        "email": teacher.email,
        "contact": teacher.contact,
        "department": teacher.department
    }


#1.4  It assigns batches to teachers
@app.post("/teacher/assign-batch")
@fixed_limiter.limit("10/minute")
def batch_assignment(
                    request:Request, 
                    batch_data: dtos.BatchAssign, 
                    teacher: models.Teacher = Depends(get_current_teacher_profile), 
                    db: Session = Depends(get_db)):
    
    # 1.Normalizing batch name (e.g., " cs-2026 " -> "CS-2026") to prevent case/space duplicates
    clean_batch_name = batch_data.batch_name.strip().upper()

    # 2. Get-or-Create in BATCHES table
    batch = db.query(models.Batch).filter(models.Batch.batch_name == clean_batch_name).first()
    if not batch:
        batch = models.Batch(batch_name=clean_batch_name)
        db.add(batch)
        db.commit()
        db.refresh(batch)  # Fetches the auto-generated batch.id

    # 3. Prevent duplicate linking in TEACHER_BATCHES
    existing_link = db.query(models.TeacherBatch).filter_by(
        teacher_id=teacher.id, 
        batch_id=batch.id
    ).first()
    
    if existing_link:
        raise HTTPException(status_code=409, detail="You are already assigned to this batch")

    # 4. Link teacher and batch in junction table
    new_link = models.TeacherBatch(teacher_id=teacher.id, batch_id=batch.id)
    db.add(new_link)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You have already assigned this batch")


    return {"message": f"Batch '{batch.batch_name}' assigned successfully!", "batch_id": batch.id, "batch_name": batch.batch_name}
    
    
#1.5 Returns all batches linked to teacher during quiz creations
@app.get("/teacher/my-batches", response_model=List[dtos.BatchOut])
@fixed_limiter.shared_limit("120/minute", scope="reads")
def linked_batches( request: Request, teacher: models.Teacher = Depends(get_current_teacher_profile), 
                   db: Session = Depends(get_db)):
   
 
   """ # 1. SQL JOIN: Fetch Batch details linked to this teacher via TeacherBatch
    batches = db.query(models.Batch).join(
        models.TeacherBatch, models.Batch.id == models.TeacherBatch.batch_id
    ).filter(
        models.TeacherBatch.teacher_id == teacher.id
    ).all() """

    # The ORM automatically navigates the teacher_batches junction table
   return teacher.batches

    
# @app.post("/create-quiz") ---> generate_preview ---> /save_quiz (to allow teacher to see the quiz if he assured with it can save in db)

MAX_PDF_BYTES = 15 * 1024 * 1024 # 15 MB max limit

#2.1 (generation of quiz through llm asynchronously)
@app.post("/generate_preview")
@sliding_limiter.limit("2/minute;15/hour", key_func=get_user_key)  # Per teacher
@sliding_limiter.limit("10/minute;200/day", key_func=get_global_key)       # Below Groq RPM cap(30/minute) as i call runs 2 tiimes for backfill so 12*2=24
async def generate_quiz(
    request: Request,
    batch_id: int = Form(...),
    topic: str = Form(...,min_length=2, max_length=150),
    num_questions: int = Form(...,ge=1,le=50),
    generation_mode: Literal["general_topic", "generate_from_content", "extract_from_quiz"] = Form(...),
    start_page: Optional[int] = Form(None,ge=1), # Optional kyunki sirf method 2 me aayega
    end_page: Optional[int] = Form(None,ge=1),   # Optional kyunki sirf method 2 me aayega
    file: Optional[UploadFile] = File(None),
    current_user: dict = Depends(teacher_batch_ownership),
    db: Session = Depends(get_db)
):  
    # authenticationa & RBAC already handled by :-check_teacher_authority
    
    if generation_mode == "generate_from_content":
        if start_page is None or end_page is None or start_page > end_page:
            raise HTTPException(status_code=400, detail="Valid start_page and end_page required (start <= end)")         
    
    # 1. Extract File Bytes (If uploaded)
    file_bytes = None
    if generation_mode != "general_topic":
        if not file:
            raise HTTPException(status_code=400, detail="PDF file is required for this mode")
        file_bytes = await file.read(MAX_PDF_BYTES + 1) # File ko memory me read kar liya and this is non-blocking
        if len(file_bytes) > MAX_PDF_BYTES:
            raise HTTPException(status_code=413, detail="PDF exceeds 10 MB limit")
        if not file_bytes.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="Invalid file: must be a real PDF")
   
    # 3. LANGCHAIN AI PIPELINE (llm question generation)
    
    generated_questions = []
    try:
        generated_questions, truncated = await ai_engine.generate_quiz_via_llm(
            mode=generation_mode,
            topic=topic,
            count=num_questions,
            file_bytes=file_bytes,
            start_page=start_page,
            end_page=end_page
        )
    except ValueError as e:      # bad/empty/scanned PDF, wrong page range
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:    # Groq unavailable / rate-limited
        raise HTTPException(status_code=503, detail=str(e))

    if generated_questions:
        return {
            "message": "preview generated, have a look",
            "questions": generated_questions,
            "truncated": truncated
        }
    else:
        raise HTTPException(
            status_code=404,
            detail="No questions could be generated for this topic from the given input."
        )

    
#2.2 (saving the quiz after teacher confirmation)
@app.post("/save_quiz")
@fixed_limiter.limit("3/minute;30/hour")  # Per teacher
def save_quiz(request: Request,
              quiz_to_save:dtos.QuizSaveSchema,
              teacher = Depends(teacher_BatchAndQuiz_ownership), 
              db: Session = Depends(get_db)):

        # authenticationa & RBAC already handled by :-check_teacher_authority         
            
        new_quiz = models.Quiz(
            title=f"{quiz_to_save.topic} Quiz",
            batch_id=quiz_to_save.batch_id, 
            teacher_id=teacher.id
            )
        db.add(new_quiz)
        db.flush()
        db.refresh(new_quiz) # it makes a select query to fetch the db auto generated  new_quiz.id and bind it the the python object

        #  Loop chala kar saare questions ko DB me add krdenge
        for q in quiz_to_save.questions:
            curr_question = models.Question(
            quiz_id=new_quiz.id,
            question_text=q.question_text,
            options=q.options, 
            correct_answer=q.correct_answer
            )
            db.add(curr_question)
    
        # Saare questions ek hi baar me commit karo (Performance optimization)
        db.commit() 
        return {"message": "Quiz created successfully!", "quiz_id": new_quiz.id}

#3 all quizzes created by teacher till date
@app.get("/my-quizzes",response_model=List[dtos.TeacherOwnQuiz])
@fixed_limiter.shared_limit("120/minute", scope="reads")
def get_my_quizzes(request:Request, teacher: models.Teacher = Depends(get_current_teacher_profile), db: Session = Depends(get_db)): 
    # SQL Join: 
    quizzes = db.query(
        models.Quiz.id,
        models.Quiz.title,
        models.Batch.batch_name
    ).join(
        models.Batch, models.Quiz.batch_id == models.Batch.id
    ).filter(
        models.Quiz.teacher_id == teacher.id
    ).all()
    
    return quizzes


# 4. LEADERBOARD API (Teacher API)
@app.get("/quiz/{quiz_id}/leaderboard", response_model=dtos.LeaderboardResponse)
@fixed_limiter.limit("30/minute")
def get_leaderboard(request:Request, quiz_id: int, current_user = Depends(teacher_BatchAndQuiz_ownership), db: Session = Depends(get_db)):

    # 1. SQL Join & Sort: Attempts aur Users table ko jodna aur highest score upar rakhna
    leaderboard_data = db.query(
        models.Student.student_name, 
        models.Attempt.score
    ).join(models.Attempt, models.Student.id == models.Attempt.student_id)\
     .filter(models.Attempt.quiz_id == quiz_id)\
     .order_by(desc(models.Attempt.score)).all()
    
    return {"quiz_id": quiz_id, "leaderboard": leaderboard_data}


# ==========================================
# STUDENT APIs
# ==========================================

# 1.0 fetching all batches available to let student decide their own batch
@app.get("/all-batches",response_model=List[dtos.BatchOut])
@fixed_limiter.shared_limit("120/minute", scope="reads")
def get_batches(request:Request, current_user:dict=Depends(require_student),
                db: Session= Depends(get_db)):
   
    # 1. Fetch all available batches, sorted alphabetically for a clean UI dropdown
    batches = db.query(models.Batch).order_by(models.Batch.batch_name).all()

    return batches

# 1.1 student profile data saving in db
@app.post("/student/complete_profile")
@fixed_limiter.limit("10/hour")
def student_complete_profile(request:Request, profile: dtos.StudentProfileCreate, current_user: dict = Depends(require_student), db: Session = Depends(get_db)):
    #check for already saved profile
    user_id=current_user.get("user_id")
    existing_student = db.query(models.Student).filter(models.Student.user_id == user_id).first()
    if existing_student:
        raise HTTPException(status_code=409, detail="Profile already exists!")
    
    # Verifying the batch_id actually exists in the 'batches' table before inserting
    batch_exists = db.query(models.Batch).filter(models.Batch.id == profile.batch_id).first()
    if not batch_exists:
        raise HTTPException(status_code=404, detail="Selected batch does not exist")
        
    #  Create the domain record linking to the auth user_id
    new_student = models.Student(
        user_id=user_id,
        student_name=profile.student_name,
        email=profile.email,
        contact=profile.contact,
        batch_id=profile.batch_id
    )
    
    db.add(new_student)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That email or contact number is already in use")
    
    return {"message": "Profile completed successfully!"}


#1.2 checking the profile complete before accessing other services
@app.get("/student/check_profile")
@fixed_limiter.shared_limit("120/minute", scope="reads")
def student_check_profile(request:Request, current_user: dict = Depends(require_student), db: Session = Depends(get_db)):
    
    # Check if a student record exists for this user_id
    student = db.query(models.Student).filter(models.Student.user_id == current_user.get("user_id")).first()
    return {"profile_completed": student is not None}


#1.3 provide the profile data to student on request
@app.get("/student/me", response_model=dtos.StudentProfileOut)
@fixed_limiter.shared_limit("120/minute", scope="reads")
def get_student_profile(request:Request, student: models.Student = Depends(get_current_student_profile)):
    return {
        "name": student.student_name,
        "email": student.email,
        "contact": student.contact,
        "batch_name": student.batch.batch_name  # ORM automatically navigates the foreign key
    }


# 2 AVAILABLE QUIZZES (Batch based filtering)
@app.get("/available-quizzes", response_model=List[dtos.AvailableQuizOut])
@fixed_limiter.shared_limit("120/minute", scope="reads")
def get_available_quizzes(request:Request, student: models.Student = Depends(get_current_student_profile), db: Session = Depends(get_db)):

    # 1. Subquery: Wo saari Quiz IDs, that student has already attempted
    attempted_quiz_ids = db.query(models.Attempt.quiz_id).filter(models.Attempt.student_id == student.id)

    # 2. Main Query: Batch match karo AUR (~in_) filter lagao ki ID attempted list me NA ho
    available_quizzes = db.query(models.Quiz).filter(
             models.Quiz.batch_id == student.batch_id,
             ~models.Quiz.id.in_(attempted_quiz_ids)  # '~' ka matlab SQL me NOT hota hai
        ).all()
    
    return available_quizzes

# 3. GET QUIZ BY ID (For attempting the quiz - Hides correct answers)
@app.get("/quiz/{quiz_id}", response_model=dtos.QuizSentDB)
@fixed_limiter.limit("10/minute")
def get_quiz_to_attempt(request:Request, quiz_id: int, student = Depends(check_student_authority), db: Session = Depends(get_db)):

    quiz=db.query(models.Quiz).filter(models.Quiz.id==quiz_id).first()
    #questions = db.query(models.Question).filter(models.Question.quiz_id == quiz_id).all()
    
    # The ORM automatically fetches all related questions
    return {"quiz_title": quiz.title, "questions": quiz.questions}


# 4. SUBMIT QUIZ & EVALUATION ENGINE
@app.post("/submit-quiz", response_model=dtos.SubmitQuizResponse)
@fixed_limiter.limit("5/minute")
def submit_quiz(request:Request, submission: dtos.QuizSubmit, student = Depends(check_student_authority), db: Session = Depends(get_db)):
    # Authenticationa & RBAC already handled by check_student_authority
    
    # Check if student already submitted this quiz
    #"Double Submit" ya "Race Condition" kehte hain,network slow hone ki wajah se request retry ho jate hai
    existing_attempt = db.query(models.Attempt).filter_by(
        student_id=student.id, 
        quiz_id=submission.quiz_id
    ).first()
    
    if existing_attempt:
        raise HTTPException(status_code=409, detail="You have already attempted this quiz!")

    #  Database se saare questions ek baar me fetch kar lo
    db_questions = db.query(models.Question).filter(models.Question.quiz_id == submission.quiz_id).all()
    
    # storing the student answer in map to prevent duplicate answer injection with all options 
    answers = {a.question_id: a.selected_option for a in submission.answers}
    score = sum(1 for q in db_questions if answers.get(q.id) == q.correct_answer)      
    
    # Score DB me save karo
    attempt = models.Attempt(student_id=student.id, quiz_id=submission.quiz_id, score=score)
    db.add(attempt)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You have already attempted this quiz!")
    
    return {"message": "Quiz submitted Successfully!",
            "total_Questions": len(db_questions),
            "score": score}

# 5. MY SCORES API (Student)
@app.get("/my-scores", response_model=List[dtos.ScoreResponse])
@fixed_limiter.shared_limit("120/minute", scope="reads")
def get_my_scores(request:Request, student: models.Student = Depends(get_current_student_profile), db: Session = Depends(get_db)):

    # 1. SQL Join: Attempts aur Quiz table ko jodna
    scores_data = db.query(
        models.Attempt.quiz_id,
        models.Quiz.title.label("quiz_title"),
        models.Attempt.score
    ).join(models.Quiz, models.Attempt.quiz_id == models.Quiz.id)\
     .filter(models.Attempt.student_id == student.id).all()
    
    # FastAPI aur Pydantic automatically is data ko List[ScoreResponse] me format kar denge
    return scores_data


@app.get("/")
@global_limiter.exempt
def health_check():
    return {"status": "ok"}