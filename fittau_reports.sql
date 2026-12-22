-- FITTAU relational schema, group 13
CREATE SCHEMA fittau DEFAULT CHARACTER SET utf8mb4;
USE fittau;

CREATE TABLE Managers (
Manager_ID CHAR(9) NOT NULL,
F_Name VARCHAR(45) NOT NULL,
L_Name VARCHAR(45) NOT NULL,
Phone VARCHAR(15) NOT NULL,
Birth_Date DATE NOT NULL,
Email VARCHAR(100) NOT NULL UNIQUE,
User_Password VARCHAR(255) NOT NULL,
PRIMARY KEY (Manager_ID)
);

CREATE TABLE Trainees (
Trainee_ID CHAR(9) NOT NULL,
F_Name VARCHAR(45) NOT NULL,
L_Name VARCHAR(45) NOT NULL,
Phone VARCHAR(15) NOT NULL,
Birth_Date DATE NOT NULL,
Email VARCHAR(100) NOT NULL UNIQUE,
User_Password VARCHAR(255) NOT NULL,
City VARCHAR(45) NOT NULL,
Street VARCHAR(45) NOT NULL,
House_Number VARCHAR(10) NOT NULL,
Registration_Date DATE NOT NULL,
Approval_Date DATE DEFAULT NULL,
Health_Declaration BOOLEAN NOT NULL DEFAULT FALSE,
PRIMARY KEY (Trainee_ID)
);

CREATE TABLE Trainers (
Trainer_ID CHAR(9) NOT NULL,
F_Name VARCHAR(45) NOT NULL,
L_Name VARCHAR(45) NOT NULL,
Phone VARCHAR(15) NOT NULL,
Birth_Date DATE NOT NULL,
Removal_Date DATE DEFAULT NULL,
PRIMARY KEY (Trainer_ID)
);

CREATE TABLE Membership_Plans (
Plan_Name VARCHAR(45) NOT NULL,
Duration_Months INT NOT NULL,
Price DECIMAL(8,2) NOT NULL,
PRIMARY KEY (Plan_Name)
);

CREATE TABLE Special_Workout_Types (
Type_Name VARCHAR(45) NOT NULL,
Difficulty_Level INT NOT NULL,
Max_Participants INT NOT NULL,
Price DECIMAL(8,2) NOT NULL,
PRIMARY KEY (Type_Name),
CHECK (Difficulty_Level BETWEEN 1 AND 5),
CHECK (Max_Participants BETWEEN 1 AND 20),
CHECK (Price > 0)
);

CREATE TABLE Fixed_Slots (
Slot_ID INT NOT NULL,
Week_Day INT NOT NULL,
Start_Time TIME NOT NULL,
Workout_Kind ENUM('Regular','Special') NOT NULL,
PRIMARY KEY (Slot_ID),
UNIQUE (Week_Day, Start_Time),
CHECK (Week_Day BETWEEN 1 AND 7)
);

CREATE TABLE Certifications (
Trainer_ID CHAR(9) NOT NULL,
Type_Name VARCHAR(45) NOT NULL,
PRIMARY KEY (Trainer_ID, Type_Name),
FOREIGN KEY (Trainer_ID) REFERENCES Trainers(Trainer_ID),
FOREIGN KEY (Type_Name) REFERENCES Special_Workout_Types(Type_Name) ON UPDATE CASCADE
);

CREATE TABLE Membership_Purchases (
Trainee_ID CHAR(9) NOT NULL,
Purchase_DateTime DATETIME NOT NULL,
Plan_Name VARCHAR(45) NOT NULL,
Amount_Paid DECIMAL(8,2) NOT NULL,
Start_Date DATE NOT NULL,
PRIMARY KEY (Trainee_ID, Purchase_DateTime),
FOREIGN KEY (Trainee_ID) REFERENCES Trainees(Trainee_ID),
FOREIGN KEY (Plan_Name) REFERENCES Membership_Plans(Plan_Name)
);

CREATE TABLE Workouts (
Slot_ID INT NOT NULL,
Workout_Date DATE NOT NULL,
Trainer_ID CHAR(9) NOT NULL,
Manager_ID CHAR(9) NOT NULL,
Type_Name VARCHAR(45) DEFAULT NULL,
PRIMARY KEY (Slot_ID, Workout_Date),
FOREIGN KEY (Slot_ID) REFERENCES Fixed_Slots(Slot_ID),
FOREIGN KEY (Trainer_ID) REFERENCES Trainers(Trainer_ID),
FOREIGN KEY (Manager_ID) REFERENCES Managers(Manager_ID),
FOREIGN KEY (Type_Name) REFERENCES Special_Workout_Types(Type_Name) ON UPDATE CASCADE
);

CREATE TABLE Registrations (
Trainee_ID CHAR(9) NOT NULL,
Slot_ID INT NOT NULL,
Workout_Date DATE NOT NULL,
Amount_Paid DECIMAL(8,2) NOT NULL DEFAULT 0,
Is_Cancelled BOOLEAN NOT NULL DEFAULT FALSE,
PRIMARY KEY (Trainee_ID, Slot_ID, Workout_Date),
FOREIGN KEY (Trainee_ID) REFERENCES Trainees(Trainee_ID),
FOREIGN KEY (Slot_ID, Workout_Date) REFERENCES Workouts(Slot_ID, Workout_Date)
);

SELECT Fixed_Slots.Week_Day, Fixed_Slots.Start_Time, Workout_Kind, 
		COUNT(DISTINCT Workouts.Workout_Date) AS Total_Workouts,
		COUNT(Registrations.Trainee_ID) / COUNT(DISTINCT Workouts.Workout_Date) AS Avg_participants
FROM Fixed_Slots LEFT JOIN Workouts ON Fixed_Slots.Slot_ID = Workouts.Slot_ID 
				AND Workouts.Workout_Date < CURDATE()
				LEFT JOIN Registrations ON Fixed_Slots.Slot_ID = Registrations.Slot_ID 
                AND Workouts.Workout_Date = Registrations.Workout_Date
    AND Registrations.Is_Cancelled = FALSE 
GROUP BY Fixed_Slots.Slot_ID
ORDER BY Avg_participants DESC;

SELECT	CASE WHEN TIMESTAMPDIFF(YEAR, Trainees.Birth_Date, CURDATE()) < 26 THEN 'Up to age 25'
        WHEN TIMESTAMPDIFF(YEAR, Trainees.Birth_Date, CURDATE()) < 36 THEN '26-35'
        WHEN TIMESTAMPDIFF(YEAR, Trainees.Birth_Date, CURDATE()) < 46 THEN '36-45'
        WHEN TIMESTAMPDIFF(YEAR, Trainees.Birth_Date, CURDATE()) < 56 THEN '46-55'
		ELSE 'From 56' END AS Age_Of_Trainees,
		COUNT(*) AS Number_Of_Registrations, 
		COUNT(DISTINCT Trainees.Trainee_ID) AS Number_Of_Trainees, 
        SUM(CASE WHEN Fixed_Slots.Workout_Kind = 'Special' THEN 1 ELSE 0 END) AS Number_Of_Special, 
        SUM(CASE WHEN Fixed_Slots.Start_Time < '12:00' THEN 1 ELSE 0 END) AS Morning, 
        SUM(CASE WHEN Fixed_Slots.Start_Time >= '12:00' AND Fixed_Slots.Start_Time < '17:00' THEN 1 ELSE 0 END) AS Noon, 
        SUM(CASE WHEN Fixed_Slots.Start_Time >= '17:00' THEN 1 ELSE 0 END) AS Evening, 
        SUM(Registrations.Amount_Paid) AS Sum_Of_Payment
FROM Trainees JOIN Registrations ON Trainees.Trainee_ID = Registrations.Trainee_ID 
			JOIN Fixed_Slots ON Fixed_Slots.Slot_ID = Registrations.Slot_ID
WHERE Registrations.Workout_Date < CURDATE() AND Registrations.Is_Cancelled = FALSE
GROUP BY Age_Of_Trainees
ORDER BY MAX(Trainees.Birth_Date) DESC;

SELECT Trainers.Trainer_ID,
		COUNT(DISTINCT Workouts.Slot_ID, Workouts.Workout_Date) AS Total_Workouts, 
        COUNT(DISTINCT CASE WHEN Type_Name IS NULL THEN Workouts.Slot_ID END, Workouts.Workout_Date) AS Regular_Workouts, 
        COUNT(DISTINCT CASE WHEN Type_Name IS NOT NULL THEN Workouts.Slot_ID END, Workouts.Workout_Date) AS Special_Workouts, 
        SUM(CASE WHEN Type_Name IS NULL AND Is_Cancelled = FALSE THEN 1 ELSE 0 END) AS Regular_Active_Reg, 
        SUM(CASE WHEN Type_Name IS NOT NULL AND Is_Cancelled = FALSE THEN 1 ELSE 0 END) AS Special_Active_Reg
FROM Workouts LEFT JOIN Registrations ON Workouts.Slot_ID = Registrations.Slot_ID 
				AND Workouts.Workout_Date = Registrations.Workout_Date 
                LEFT JOIN Trainers ON Trainers.Trainer_ID = Workouts.Trainer_ID
WHERE Workouts.Workout_Date < CURDATE()
GROUP BY Trainers.Trainer_ID
ORDER BY Total_Workouts DESC;


SELECT r.Trainee_ID, YEAR(r.Workout_Date) AS Workout_Year, MONTH(r.Workout_Date) AS Workout_Month,
SUM(CASE WHEN r.Is_Cancelled=0 THEN 1 ELSE 0 END) AS Active_special_regs, 
SUM(CASE WHEN r.Is_Cancelled=0 AND r.Amount_Paid=0 THEN 1 ELSE 0 END) AS Free_special_regs,
SUM(CASE WHEN r.Amount_Paid>0 THEN 1 ELSE 0 END) AS Paid_regs_incl_cancelled,
SUM(r.Amount_Paid) AS Total_extra_paid
FROM Registrations r
JOIN Workouts w ON r.Slot_ID= w.Slot_ID AND  w.Workout_Date = r.Workout_Date 
JOIN Fixed_Slots fs ON w.Slot_ID=fs.Slot_ID
WHERE fs.Workout_Kind='Special'
GROUP BY r.Trainee_ID, YEAR(r.Workout_Date), MONTH(r.Workout_Date)
ORDER BY r.Trainee_ID,Workout_Year, Workout_Month;


SELECT Workouts.Workout_Date, 
		COUNT(DISTINCT Workouts.Slot_ID) AS Total_Workouts, 
		COUNT(CASE
				WHEN Registrations.Is_Cancelled = FALSE THEN 1 END) AS Active_Registrations,
        COUNT(CASE
				WHEN Registrations.Is_Cancelled = TRUE THEN 1 END) AS Cancelled_Registrations,
		IFNULL(SUM(Registrations.Amount_Paid), 0) AS Extra_Payments
FROM Workouts LEFT JOIN Registrations ON Workouts.Slot_ID = Registrations.Slot_ID 
                AND Workouts.Workout_Date = Registrations.Workout_Date
WHERE Workouts.Workout_Date < CURDATE()
GROUP BY Workouts.Workout_Date
ORDER BY Workouts.Workout_Date;


