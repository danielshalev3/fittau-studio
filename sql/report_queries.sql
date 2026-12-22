USE fittau;
SET @date_from = '2026-07-01', @date_to = CURDATE();

-- [users] active / inactive / pending users, today
SELECT IFNULL(SUM(Approved AND Health_Declaration AND Covered), 0)          AS active,
       IFNULL(SUM(Approved AND NOT (Health_Declaration AND Covered)), 0)    AS inactive,
       IFNULL(SUM(Approved AND NOT Covered), 0)                             AS no_membership,
       IFNULL(SUM(Approved AND Covered AND NOT Health_Declaration), 0)      AS not_signed,
       IFNULL(SUM(NOT Approved), 0)                                         AS pending,
       COUNT(*)                                                             AS total
FROM (
    SELECT t.Health_Declaration,
           t.Approval_Date IS NOT NULL AS Approved,
           EXISTS (SELECT 1
                   FROM Membership_Purchases mp
                   JOIN Membership_Plans pl ON pl.Plan_Name = mp.Plan_Name
                   WHERE mp.Trainee_ID = t.Trainee_ID
                     AND mp.Start_Date <= CURDATE()
                     AND DATE_ADD(mp.Start_Date, INTERVAL pl.Duration_Months MONTH) > CURDATE()) AS Covered
    FROM Trainees t
) AS User_Status;

-- [summary] registrations and cancellations in the period
SELECT COUNT(*)                                             AS registrations,
       IFNULL(SUM(Is_Cancelled = FALSE), 0)                 AS active,
       IFNULL(SUM(Is_Cancelled = TRUE), 0)                  AS cancelled,
       IFNULL(SUM(Amount_Paid > 0), 0)                      AS paid_extra
FROM Registrations
WHERE Workout_Date BETWEEN @date_from AND @date_to;

-- [monthly] registrations and cancellations by month of the workout
SELECT DATE_FORMAT(r.Workout_Date, '%Y-%m')                               AS month,
       SUM(r.Is_Cancelled = FALSE AND fs.Workout_Kind = 'Regular')        AS regular_active,
       SUM(r.Is_Cancelled = FALSE AND fs.Workout_Kind = 'Special')        AS special_active,
       SUM(r.Is_Cancelled = TRUE)                                         AS cancelled,
       COUNT(*)                                                           AS total,
       100 * SUM(r.Is_Cancelled = TRUE) / COUNT(*)                        AS cancel_rate
FROM Registrations r
JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
WHERE r.Workout_Date BETWEEN @date_from AND @date_to
GROUP BY month
ORDER BY month;

-- [occupancy] average participants and occupancy of each fixed slot
SELECT fs.Week_Day                                                        AS week_day,
       TIME_FORMAT(fs.Start_Time, '%H:%i')                                AS start_time,
       fs.Workout_Kind                                                    AS kind,
       COUNT(h.Workout_Date)                                              AS workouts,
       AVG(h.Participants)                                                AS avg_participants,
       AVG(h.Capacity)                                                    AS capacity,
       100 * SUM(h.Participants) / SUM(h.Capacity)                        AS occupancy_rate
FROM Fixed_Slots fs
LEFT JOIN (
    SELECT w.Slot_ID, w.Workout_Date,
           IFNULL(st.Max_Participants, 20) AS Capacity,
           (SELECT COUNT(*) FROM Registrations r
            WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
              AND r.Is_Cancelled = FALSE) AS Participants
    FROM Workouts w
    JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
    LEFT JOIN Special_Workout_Types st ON st.Type_Name = w.Type_Name
    WHERE w.Workout_Date BETWEEN @date_from AND @date_to
      AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
) AS h ON h.Slot_ID = fs.Slot_ID
GROUP BY fs.Slot_ID
ORDER BY avg_participants DESC, fs.Week_Day, fs.Start_Time;

-- [occupancy_total] occupancy of all the workouts together
SELECT COUNT(*)                                             AS workouts,
       IFNULL(SUM(Participants), 0)                         AS participants,
       IFNULL(SUM(Capacity), 0)                             AS capacity,
       100 * SUM(Participants) / SUM(Capacity)              AS occupancy_rate
FROM (
    SELECT IFNULL(st.Max_Participants, 20) AS Capacity,
           (SELECT COUNT(*) FROM Registrations r
            WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
              AND r.Is_Cancelled = FALSE) AS Participants
    FROM Workouts w
    JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
    LEFT JOIN Special_Workout_Types st ON st.Type_Name = w.Type_Name
    WHERE w.Workout_Date BETWEEN @date_from AND @date_to
      AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
) AS h;

-- [revenue] income by month: memberships by purchase date, special workouts by workout date
SELECT month,
       SUM(membership_amount)                               AS membership_revenue,
       SUM(extra_amount)                                    AS extra_revenue,
       SUM(membership_amount + extra_amount)                AS total_revenue
FROM (
    SELECT DATE_FORMAT(Purchase_DateTime, '%Y-%m') AS month, Amount_Paid AS membership_amount, 0 AS extra_amount
    FROM Membership_Purchases
    WHERE DATE(Purchase_DateTime) BETWEEN @date_from AND @date_to
    UNION ALL
    SELECT DATE_FORMAT(Workout_Date, '%Y-%m'), 0, Amount_Paid
    FROM Registrations
    WHERE Amount_Paid > 0 AND Workout_Date BETWEEN @date_from AND @date_to
) AS All_Payments
GROUP BY month
ORDER BY month;

-- [plan_sales] purchases and income of each membership plan
SELECT pl.Plan_Name                                         AS plan_name,
       COUNT(mp.Trainee_ID)                                 AS purchases,
       IFNULL(SUM(mp.Amount_Paid), 0)                       AS revenue
FROM Membership_Plans pl
LEFT JOIN Membership_Purchases mp ON mp.Plan_Name = pl.Plan_Name
     AND DATE(mp.Purchase_DateTime) BETWEEN @date_from AND @date_to
GROUP BY pl.Plan_Name, pl.Duration_Months
ORDER BY pl.Duration_Months;

-- [types] demand for each special workout type
SELECT st.Type_Name                                         AS type_name,
       st.Difficulty_Level                                  AS difficulty_level,
       COUNT(h.Slot_ID)                                     AS workouts,
       IFNULL(SUM(h.Participants), 0)                       AS participants,
       IFNULL(SUM(h.Cancelled), 0)                          AS cancelled,
       100 * SUM(h.Participants) / (COUNT(h.Slot_ID) * st.Max_Participants) AS occupancy_rate,
       IFNULL(SUM(h.Extra), 0)                              AS extra_revenue
FROM Special_Workout_Types st
LEFT JOIN (
    SELECT w.Type_Name, w.Slot_ID, w.Workout_Date,
           IFNULL(SUM(r.Is_Cancelled = FALSE), 0)           AS Participants,
           IFNULL(SUM(r.Is_Cancelled = TRUE), 0)            AS Cancelled,
           IFNULL(SUM(r.Amount_Paid), 0)                    AS Extra
    FROM Workouts w
    JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
    LEFT JOIN Registrations r ON r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
    WHERE w.Type_Name IS NOT NULL
      AND w.Workout_Date BETWEEN @date_from AND @date_to
      AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
    GROUP BY w.Type_Name, w.Slot_ID, w.Workout_Date
) AS h ON h.Type_Name = st.Type_Name
GROUP BY st.Type_Name
ORDER BY participants DESC, st.Type_Name;

-- [trainer_activity] workouts that each trainer gave, and their active registrations
SELECT CONCAT(t.F_Name, ' ', t.L_Name)                      AS full_name,
       t.Removal_Date IS NOT NULL                           AS is_removed,
       SUM(h.Type_Name IS NULL)                             AS regular_workouts,
       SUM(h.Type_Name IS NOT NULL)                         AS special_workouts,
       SUM(h.Participants)                                  AS participants,
       AVG(h.Participants)                                  AS avg_participants
FROM Trainers t
JOIN (
    SELECT w.Trainer_ID, w.Type_Name,
           (SELECT COUNT(*) FROM Registrations r
            WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
              AND r.Is_Cancelled = FALSE) AS Participants
    FROM Workouts w
    JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
    WHERE w.Workout_Date BETWEEN @date_from AND @date_to
      AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
) AS h ON h.Trainer_ID = t.Trainer_ID
GROUP BY t.Trainer_ID
ORDER BY COUNT(*) DESC;
