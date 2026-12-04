#include "TrampilotTraffic.h"
#include "Components/TextRenderComponent.h"

#include "Trampilot.h"
#include "TrampilotCars.h"
#include "TramPawn.h"
#include "TrampilotRoute.h"
#include "TrampilotWeather.h"

#include "Components/InstancedStaticMeshComponent.h"
#include "Components/PointLightComponent.h"
#include "Kismet/GameplayStatics.h"
#include "Camera/PlayerCameraManager.h"
#include "Components/SplineComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "EngineUtils.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Dom/JsonObject.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

namespace
{
	using TrampilotCars::NumFloats;
	using TrampilotCars::NumCarModels;
	using TrampilotCars::CarModels;
	using TrampilotCars::CarModelFor;
	using TrampilotCars::PaintFor;
	const FTransform Hidden(FQuat::Identity, FVector(0.0, 0.0, -3000.0), FVector(0.001));   // a car that is not on the road
	constexpr double LeadDistance = 650.0;     // cm: how far ahead on its lane a car aims
	constexpr double MinTurnRadius = 620.0;    // cm: tightest circle a car drives
	/** Half the length of each model in cm (Tools/build-street-life.py), for the gap a car keeps behind another. */
	const double HalfLength[NumCarModels] = { 214.0, 235.0, 253.0, 238.0, 181.0, 226.0, 223.0, 227.0, 235.0, 330.0, 135.0, 236.0, 297.0, 248.0, 600.0, 505.0 };

	// the parts of a person, in the order of EPart; meshes are /Game/People/SM_<body>_<part>
	const TCHAR* PartNames[] = { TEXT("Torso"), TEXT("Hips"), TEXT("Head"), TEXT("UpperArmL"), TEXT("UpperArmR"),
		TEXT("ForearmL"), TEXT("ForearmR"), TEXT("ThighL"), TEXT("ThighR"), TEXT("ShinL"), TEXT("ShinR") };

	uint32 Next(uint32& Seed)
	{
		Seed = Seed * 1664525u + 1013904223u;
		return Seed >> 8;
	}

	double Unit(uint32& Seed)
	{
		return double(Next(Seed) & 0xFFFFu) / 65535.0;
	}

	/** The body on its springs: pitch from the change of speed, roll from the turn rate, both followed smoothly. */
	FRotator CarBody(FVector& LastForward, const FVector& Forward, double LastSpeed, double Speed, double& Pitch, double& Roll, float DeltaSeconds)
	{
		if (DeltaSeconds > 0.0f)
		{
			const double Accel = (Speed - LastSpeed) / DeltaSeconds;
			const double TurnRate = FMath::Atan2(LastForward.X * Forward.Y - LastForward.Y * Forward.X, LastForward | Forward) / DeltaSeconds;
			const double Follow = 1.0 - FMath::Exp(-DeltaSeconds * 4.0);
			Pitch += (FMath::Clamp(Accel * 0.45, -2.2, 1.6) - Pitch) * Follow;
			Roll += (FMath::Clamp(-TurnRate * Speed * 0.35, -2.5, 2.5) - Roll) * Follow;
		}
		LastForward = Forward;
		FRotator Rotation = Forward.Rotation();
		Rotation.Pitch += Pitch;
		Rotation.Roll += Roll;
		return Rotation;
	}

	/** Brake lamps: on while a car slows down or stands with its foot on the brake. */
	void UpdateBrakeLamps(UInstancedStaticMeshComponent* Instances, int32 Index, double& LastSpeed, double Speed, float& Lamps, float DeltaSeconds)
	{
		const bool bBraking = Speed < 0.4 || (DeltaSeconds > 0.0f && (LastSpeed - Speed) / DeltaSeconds > 0.7);
		const float Wanted = bBraking ? 2.0f : 1.0f;
		LastSpeed = Speed;
		if (Instances && Wanted != Lamps)
		{
			Lamps = Wanted;
			Instances->SetCustomDataValue(Index, 7, Wanted, true);
		}
	}

	/** Lights: 1 for a car that is driving (its lamps glow at night), 2 braking, 0 for everything else. */
	void SetColours(UInstancedStaticMeshComponent* Instances, int32 Index, const FLinearColor& Primary, const FLinearColor& Secondary, float Random, float Lights = 0.0f)
	{
		const float Floats[NumFloats] = { Primary.R, Primary.G, Primary.B, Random, Secondary.R, Secondary.G, Secondary.B, Lights };
		Instances->SetCustomData(Index, MakeArrayView(Floats, NumFloats));
	}

	double Dot2D(const FVector& A, const FVector& B)
	{
		return A.X * B.X + A.Y * B.Y;
	}

	double Cross2D(const FVector& A, const FVector& B)
	{
		return A.X * B.Y - A.Y * B.X;
	}
}

ATrampilotTraffic::ATrampilotTraffic()
{
	PrimaryActorTick.bCanEverTick = true;
	SceneRoot = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
	SceneRoot->SetMobility(EComponentMobility::Static);
	RootComponent = SceneRoot;
}

FVector ATrampilotTraffic::ToWorld(const FVector& Local) const
{
	const FVector World = FRouteData::ToWorld(Local);
	return Route.IsValid() ? Route->GetActorTransform().TransformPosition(World) : World;
}

UInstancedStaticMeshComponent* ATrampilotTraffic::MakeInstances(const TCHAR* MeshName, const TCHAR* Label, bool bMoving, const TCHAR* Folder)
{
	const FString Path = FString::Printf(TEXT("/Game/%s/%s.%s"), Folder, MeshName, MeshName);
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet);
	if (!Mesh)
	{
		UE_LOG(LogTrampilot, Warning, TEXT("Traffic: %s is missing (run Tools/build-real-city.ps1)"), *Path);
		return nullptr;
	}
	UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(this,
		MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), FName(*FString::Printf(TEXT("%s_%s"), Label, MeshName))), RF_Transient);
	Instances->SetupAttachment(SceneRoot);
	Instances->SetMobility(bMoving ? EComponentMobility::Movable : EComponentMobility::Static);
	Instances->SetStaticMesh(Mesh);
	Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	Instances->SetNumCustomDataFloats(NumFloats);
	return Instances;
}

void ATrampilotTraffic::BeginPlay()
{
	Super::BeginPlay();
	for (TActorIterator<ATrampilotRoute> It(GetWorld()); It; ++It)
	{
		Route = *It;
		break;
	}
	if (!Route.IsValid())
	{
		SetActorTickEnabled(false);
		return;
	}
	if (!Route->IsBuilt())
	{
		Route->Build();
	}
	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / Route->DataFile.Replace(TEXT("Route_"), TEXT("Traffic_")));
	if (!Route->HasRealCity() || !FTrafficData::LoadFromFile(Path, Data))
	{
		SetActorTickEnabled(false);
		return;
	}
	FParse::Value(FCommandLine::Get(), TEXT("Cars="), NumCars);
	FParse::Value(FCommandLine::Get(), TEXT("People="), NumWalkers);
	// test switches, to see what a part of the street life costs
	if (FParse::Param(FCommandLine::Get(), TEXT("NoDrives")))
	{
		Data.Drives.Reset();
	}
	if (FParse::Param(FCommandLine::Get(), TEXT("NoParked")))
	{
		Data.Parked.Reset();
	}
	if (FParse::Param(FCommandLine::Get(), TEXT("NoWaiting")))
	{
		Data.Waiting.Reset();
	}

	SpawnParkedCars();
	SpawnCars();
	SpawnSignals();
	SpawnPeople();
	if (bOtherTrams)
	{
		SpawnOtherTrams();
	}
	UE_LOG(LogTrampilot, Log, TEXT("Traffic: %d parked cars, %d cars driving, %d people (%d of them waiting at stops), %d other trams"),
		Data.Parked.Num(), Cars.Num(), People.Num(), Data.Waiting.Num(), OtherTrams.Num());
}

void ATrampilotTraffic::SpawnParkedCars()
{
	TArray<FTransform> Transforms[NumCarModels];
	TArray<FLinearColor> Paints[NumCarModels];
	for (int32 Index = 0; Index < Data.Parked.Num(); ++Index)
	{
		const FTrafficData::FSpot& Spot = Data.Parked[Index];
		uint32 Seed = uint32(Index) * 2654435761u + 77u;
		const double Roll = Unit(Seed);
		const int32 Model = TrampilotCars::ParkedModelFor(Roll);
		// heading 0 = east, 90 = north; north is world -Y
		Transforms[Model].Emplace(FRotator(0.0, -Spot.HeadingDeg, 0.0), ToWorld(Spot.Position));
		Paints[Model].Add(PaintFor(Model, Seed));
	}
	for (int32 Model = 0; Model < NumCarModels; ++Model)
	{
		UInstancedStaticMeshComponent* Instances = MakeInstances(CarModels[Model], TEXT("Parked"), false);
		CarInstances.Add(Instances);
		if (!Instances || Transforms[Model].Num() == 0)
		{
			continue;
		}
		Instances->SetCullDistances(0, 40000);      // as the cells' parked cars: beyond 400 m a car is a few pixels
		Instances->AddInstances(Transforms[Model], false, true);
		static const bool bWheelTest = FParse::Param(FCommandLine::Get(), TEXT("WheelTest"));   // turns parked rims, for checks
		for (int32 Index = 0; Index < Paints[Model].Num(); ++Index)
		{
			SetColours(Instances, Index, Paints[Model][Index], FLinearColor::Black, 0.0f);
			if (bWheelTest)
			{
				Instances->SetCustomDataValue(Index, 5, 0.12f, false);
			}
		}
		Instances->RegisterComponent();
	}
}

void ATrampilotTraffic::SpawnCars()
{
	CarTransforms.SetNum(NumCarModels);
	const FTrafficData::FNetwork& Net = Data.Drive;
	double TotalLength = 0.0;
	for (const FTrafficData::FEdge& Edge : Net.Edges)
	{
		TotalLength += Edge.Length;
	}
	TArray<FLinearColor> Paints[NumCarModels];
	// Recorded drives: one car per drive, shown only while its drive lasts.
	for (int32 Index = 0; Index < Data.Drives.Num(); ++Index)
	{
		FCar Car;
		Car.Drive = Index;
		Car.Seed = uint32(Index) * 747796405u + 2891336453u;
		const double Roll = Unit(Car.Seed);
		Car.Model = CarModelFor(Roll);
		Car.Instance = INDEX_NONE;          // it takes a place in the pool when its drive begins
		Car.Paint = PaintFor(Car.Model, Car.Seed);
		Cars.Add(Car);
	}
	if (Data.Drives.Num() > 0)
	{
		// how many cars of a model are on the road at the busiest moment, and half as many again for those a tram holds up
		int32 Busiest[NumCarModels] = {};
		for (double Time = 0.0; Time < Data.DriveLoopSeconds; Time += 5.0)
		{
			int32 Now[NumCarModels] = {};
			for (const FCar& Car : Cars)
			{
				const FTrafficData::FDrive& Drive = Data.Drives[Car.Drive];
				Now[Car.Model] += (Time >= Drive.Start && Time < Drive.Start + Drive.Points.Num()) ? 1 : 0;
			}
			for (int32 Model = 0; Model < NumCarModels; ++Model)
			{
				Busiest[Model] = FMath::Max(Busiest[Model], Now[Model]);
			}
		}
		FreeCarSlots.SetNum(NumCarModels);
		for (int32 Model = 0; Model < NumCarModels; ++Model)
		{
			const int32 Pool = Busiest[Model] + Busiest[Model] / 2 + 4;
			for (int32 Slot = Pool - 1; Slot >= 0; --Slot)
			{
				FreeCarSlots[Model].Add(Slot);
			}
			CarTransforms[Model].Init(Hidden, Pool);
		}
	}
	for (int32 Index = 0; Index < NumCars && TotalLength > 50.0 && Data.Drives.Num() == 0; ++Index)
	{
		FCar Car;
		Car.Seed = uint32(Index) * 747796405u + 2891336453u;
		// spread over the network by length
		double At = Unit(Car.Seed) * TotalLength;
		for (int32 Edge = 0; Edge < Net.Edges.Num(); ++Edge)
		{
			if (At <= Net.Edges[Edge].Length || Edge == Net.Edges.Num() - 1)
			{
				Car.Edge = Edge;
				Car.S = FMath::Clamp(At, 0.0, Net.Edges[Edge].Length);
				break;
			}
			At -= Net.Edges[Edge].Length;
		}
		Car.bForward = Unit(Car.Seed) < 0.5;
		Car.Pace = 0.85 + 0.25 * Unit(Car.Seed);
		const double Roll = Unit(Car.Seed);
		Car.Model = CarModelFor(Roll);
		Car.Instance = CarTransforms[Car.Model].Add(FTransform::Identity);
		Paints[Car.Model].Add(PaintFor(Car.Model, Car.Seed));
		Cars.Add(Car);
	}
	for (int32 Model = 0; Model < NumCarModels; ++Model)
	{
		UInstancedStaticMeshComponent* Instances = MakeInstances(CarModels[Model], TEXT("Driving"), true);
		CarInstances.Add(Instances);
		if (!Instances || CarTransforms[Model].Num() == 0)
		{
			continue;
		}
		Instances->AddInstances(CarTransforms[Model], false, true);
		for (int32 Index = 0; Index < Paints[Model].Num(); ++Index)
		{
			SetColours(Instances, Index, Paints[Model][Index], FLinearColor::Black, 0.0f, 1.0f);
		}
		Instances->RegisterComponent();
	}
}

void ATrampilotTraffic::SpawnPeople()
{
	const FTrafficData::FNetwork& Net = Data.Walk;
	double TotalLength = 0.0;
	for (const FTrafficData::FEdge& Edge : Net.Edges)
	{
		TotalLength += Edge.Length;
	}
	for (int32 Index = 0; Index < NumWalkers && TotalLength > 50.0; ++Index)
	{
		FPerson Person;
		Person.Seed = uint32(Index) * 2246822519u + 3266489917u;
		double At = Unit(Person.Seed) * TotalLength;
		for (int32 Edge = 0; Edge < Net.Edges.Num(); ++Edge)
		{
			if (At <= Net.Edges[Edge].Length || Edge == Net.Edges.Num() - 1)
			{
				Person.Edge = Edge;
				Person.S = FMath::Clamp(At, 0.0, Net.Edges[Edge].Length);
				break;
			}
			At -= Net.Edges[Edge].Length;
		}
		Person.bForward = Unit(Person.Seed) < 0.5;
		Person.Pace = 1.05 + 0.5 * Unit(Person.Seed);
		Person.Side = 0.25 + 0.7 * Unit(Person.Seed);
		Person.Phase = Unit(Person.Seed) * UE_DOUBLE_TWO_PI;
		People.Add(Person);
	}
	for (int32 Index = 0; Index < Data.Waiting.Num(); ++Index)
	{
		const FTrafficData::FSpot& Spot = Data.Waiting[Index];
		FPerson Person;
		Person.bWaiting = true;
		Person.Seed = uint32(Index) * 3266489917u + 668265263u;
		Person.Position = ToWorld(Spot.Position);
		const double Heading = FMath::DegreesToRadians(Spot.HeadingDeg);
		Person.Forward = FVector(FMath::Cos(Heading), -FMath::Sin(Heading), 0.0);
		Person.Home = Person.Position;
		Person.HomeForward = Person.Forward;
		Person.Pace = 1.15 + 0.4 * double((Person.Seed >> 16) & 0xFF) / 255.0;
		Person.bPhone = Unit(Person.Seed) < 0.4;
		People.Add(Person);
	}

	if (!LoadBodies())
	{
		UE_LOG(LogTrampilot, Warning, TEXT("Traffic: no people: Content/Data/People.json or /Game/People is missing (Tools/build-people.py, Tools/import-people.py)"));
		People.Reset();
		return;
	}
	// Who is who: men and women about half and half, whatever the cast is.
	TArray<int32> Men, Women;
	for (int32 Index = 0; Index < Bodies.Num(); ++Index)
	{
		(Bodies[Index].bWoman ? Women : Men).Add(Index);
	}
	for (FPerson& Person : People)
	{
		uint32 Seed = Person.Seed ^ 0x9E3779B9u;
		const TArray<int32>& Group = (Women.Num() > 0 && (Men.Num() == 0 || Unit(Seed) < 0.5)) ? Women : Men;
		Person.Body = Group[int32(Next(Seed) % uint32(Group.Num()))];
		Person.Instance = Bodies[Person.Body].Count++;
		Person.Height = 0.95 + 0.10 * Unit(Seed);
		Person.Girth = 0.95 + 0.13 * Unit(Seed);
	}
	PartTransforms.SetNum(Bodies.Num() * NumParts);
	for (int32 Body = 0; Body < Bodies.Num(); ++Body)
	{
		for (int32 Part = 0; Part < NumParts; ++Part)
		{
			PartTransforms[Body * NumParts + Part].SetNum(Bodies[Body].Count);
			UInstancedStaticMeshComponent* Instances = Bodies[Body].Count > 0
				? MakeInstances(*FString::Printf(TEXT("SM_%s_%s"), *Bodies[Body].Name, PartNames[Part]), TEXT("People"), true, TEXT("People")) : nullptr;
			PartInstances.Add(Instances);
		}
	}
	for (int32 Index = 0; Index < People.Num(); ++Index)
	{
		PoseFigure(People[Index], Index, 0.0);
	}
	for (int32 Index = 0; Index < PartInstances.Num(); ++Index)
	{
		if (UInstancedStaticMeshComponent* Instances = PartInstances[Index])
		{
			Instances->AddInstances(PartTransforms[Index], false, true);
		}
	}
	UmbrellaInstances = MakeInstances(TEXT("SM_Umbrella"), TEXT("Umbrellas"), true);
	if (UmbrellaInstances)
	{
		UmbrellaTransforms.Init(Hidden, People.Num());
		UmbrellaInstances->AddInstances(UmbrellaTransforms, false, true);
		// black, navy, red, tartan-ish green, transparent-ish grey, a few bright ones
		static const FLinearColor Canopies[] = { FLinearColor(0.01f, 0.01f, 0.012f), FLinearColor(0.012f, 0.02f, 0.06f), FLinearColor(0.30f, 0.02f, 0.02f),
			FLinearColor(0.02f, 0.06f, 0.03f), FLinearColor(0.35f, 0.36f, 0.37f), FLinearColor(0.55f, 0.35f, 0.02f), FLinearColor(0.01f, 0.01f, 0.012f) };
		for (int32 Index = 0; Index < People.Num(); ++Index)
		{
			uint32 Seed = People[Index].Seed ^ 0x7A11u;
			SetColours(UmbrellaInstances, Index, Canopies[Next(Seed) % UE_ARRAY_COUNT(Canopies)], FLinearColor::Black, 0.0f);
		}
		UmbrellaInstances->RegisterComponent();
	}
	// the phones of those who look at one
	PhoneInstances = MakeInstances(TEXT("SM_Phone"), TEXT("Phones"), true);
	if (PhoneInstances)
	{
		PhoneTransforms.Init(Hidden, People.Num());
		PhoneInstances->AddInstances(PhoneTransforms, false, true);
		PhoneInstances->RegisterComponent();
	}
	// shopping bags: about one in five people carries one in the left hand
	BagInstances = MakeInstances(TEXT("SM_Bag"), TEXT("Bags"), true);
	if (BagInstances)
	{
		BagTransforms.Init(Hidden, People.Num());
		BagInstances->AddInstances(BagTransforms, false, true);
		// brown paper, white paper, the orange of a supermarket bag, a dark cloth tote, a red one
		static const FLinearColor Bags[] = { FLinearColor(0.33f, 0.20f, 0.09f), FLinearColor(0.70f, 0.69f, 0.66f), FLinearColor(0.75f, 0.25f, 0.02f),
			FLinearColor(0.04f, 0.04f, 0.045f), FLinearColor(0.35f, 0.03f, 0.03f), FLinearColor(0.42f, 0.38f, 0.30f) };
		for (int32 Index = 0; Index < People.Num(); ++Index)
		{
			uint32 Seed = People[Index].Seed ^ 0xBA65u;
			SetColours(BagInstances, Index, Bags[Next(Seed) % UE_ARRAY_COUNT(Bags)], FLinearColor::Black, 0.0f);
		}
		BagInstances->RegisterComponent();
	}
	// every part of a person carries the same random number: the clothes' material varies its shade with it.
	// The clothes take a colour for the season: dark coats from November to March, lighter things in summer.
	int32 Day = FDateTime::Now().GetDayOfYear();
	for (TActorIterator<ATrampilotWeather> It(GetWorld()); It; ++It)
	{
		Day = It->GetDayOfYear();
		break;
	}
	const double Winter = FMath::Clamp(FMath::Cos((Day - 15) * 2.0 * UE_DOUBLE_PI / 365.0) * 1.6, 0.0, 1.0);
	static const FLinearColor Coats[] = { FLinearColor(0.18f, 0.18f, 0.20f), FLinearColor(0.12f, 0.14f, 0.24f), FLinearColor(0.30f, 0.30f, 0.30f),
		FLinearColor(0.30f, 0.22f, 0.15f), FLinearColor(0.16f, 0.22f, 0.17f), FLinearColor(0.55f, 0.42f, 0.28f), FLinearColor(0.40f, 0.12f, 0.12f) };
	static const FLinearColor Summer[] = { FLinearColor(1.0f, 1.0f, 1.0f), FLinearColor(1.1f, 1.05f, 0.95f), FLinearColor(0.85f, 0.95f, 1.15f),
		FLinearColor(1.15f, 0.9f, 0.85f), FLinearColor(0.9f, 1.05f, 0.9f) };
	for (const FPerson& Person : People)
	{
		uint32 Seed = Person.Seed ^ 0x51ED270Bu;
		const float Random = float(Unit(Seed));
		const FLinearColor Clothes = FMath::Lerp(Summer[Next(Seed) % UE_ARRAY_COUNT(Summer)], Coats[Next(Seed) % UE_ARRAY_COUNT(Coats)], float(Winter));
		for (int32 Part = 0; Part < NumParts; ++Part)
		{
			if (UInstancedStaticMeshComponent* Instances = PartInstances[Person.Body * NumParts + Part])
			{
				SetColours(Instances, Person.Instance, Clothes, FLinearColor::White, Random);
			}
		}
	}
	for (UInstancedStaticMeshComponent* Instances : PartInstances)
	{
		if (Instances)
		{
			Instances->RegisterComponent();
		}
	}
}

bool ATrampilotTraffic::LoadBodies()
{
	Bodies.Reset();
	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / TEXT("Data/People.json"));
	FString Text;
	TSharedPtr<FJsonObject> Root;
	if (!FFileHelper::LoadFileToString(Text, *Path) || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) || !Root.IsValid())
	{
		return false;
	}
	const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
	if (!Root->TryGetArrayField(TEXT("people"), Items) || !Items)
	{
		return false;
	}
	for (const TSharedPtr<FJsonValue>& Item : *Items)
	{
		const TSharedPtr<FJsonObject> Entry = Item->AsObject();
		if (!Entry.IsValid())
		{
			continue;
		}
		FBody Body;
		Entry->TryGetStringField(TEXT("name"), Body.Name);
		Entry->TryGetBoolField(TEXT("woman"), Body.bWoman);
		Entry->TryGetNumberField(TEXT("height"), Body.Height);
		Entry->TryGetNumberField(TEXT("pivot_above_hip"), Body.PivotAboveHip);
		Entry->TryGetNumberField(TEXT("hip_half"), Body.HipHalf);
		Entry->TryGetNumberField(TEXT("hip_forward"), Body.HipForward);
		Entry->TryGetNumberField(TEXT("thigh"), Body.Thigh);
		Entry->TryGetNumberField(TEXT("shin"), Body.Shin);
		Entry->TryGetNumberField(TEXT("shoulder_rise"), Body.ShoulderRise);
		Entry->TryGetNumberField(TEXT("shoulder_half"), Body.ShoulderHalf);
		Entry->TryGetNumberField(TEXT("shoulder_forward"), Body.ShoulderForward);
		Entry->TryGetNumberField(TEXT("upper_arm"), Body.UpperArm);
		Entry->TryGetNumberField(TEXT("neck_rise"), Body.NeckRise);
		Entry->TryGetNumberField(TEXT("neck_forward"), Body.NeckForward);
		Entry->TryGetNumberField(TEXT("arm_splay"), Body.ArmSplay);
		Entry->TryGetNumberField(TEXT("elbow_rest"), Body.ElbowRest);
		// only bodies that have been imported
		const FString Torso = FString::Printf(TEXT("/Game/People/SM_%s_Torso.SM_%s_Torso"), *Body.Name, *Body.Name);
		if (!Body.Name.IsEmpty() && LoadObject<UStaticMesh>(nullptr, *Torso, nullptr, LOAD_NoWarn | LOAD_Quiet))
		{
			Bodies.Add(MoveTemp(Body));
		}
	}
	return Bodies.Num() > 0;
}

void ATrampilotTraffic::SpawnOtherTrams()
{
	auto LoadModule = [](const TCHAR* Name)
	{
		const FString Path = FString::Printf(TEXT("/Game/Tram/%s.%s"), Name, Name);
		return LoadObject<UStaticMesh>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet);
	};
	const TArray<ATramPawn::FTrainModule>& Train = ATramPawn::GetTrain();
	if (Train.Num() == 0 || !LoadModule(*Train[0].Mesh))
	{
		return;
	}
	int32 PlayerTrack = 0;
	FParse::Value(FCommandLine::Get(), TEXT("TramTrack="), PlayerTrack);
	// Lines 4, 13 and 17 share Limmatstrasse: on the other track a tram comes every few minutes, so two run
	// there, well apart (the second keeps its distance from the first, see UpdateOtherTrams).
	for (int32 Slot = 0; Slot < Route->GetNumTracks() * 2; ++Slot)
	{
		const int32 Track = Slot / 2;
		const USplineComponent* Spline = Route->GetTrackSpline(Track);
		if (Track == PlayerTrack || !Spline)
		{
			continue;
		}
		FOtherTram Other;
		Other.Track = Track;
		Other.Distance = Spline->GetSplineLength() * (Slot % 2 == 0 ? 0.3 : 0.8);
		Other.FirstModule = TramModules.Num();
		while (Other.NextStop < Route->GetNumStops(Track) && Route->GetStopDistance(Track, Other.NextStop) < Other.Distance + 2500.0)
		{
			++Other.NextStop;
		}
		for (int32 Module = 0; Module < Train.Num(); ++Module)
		{
			UStaticMeshComponent* Mesh = NewObject<UStaticMeshComponent>(this, MakeUniqueObjectName(this, UStaticMeshComponent::StaticClass(), TEXT("OtherTram")), RF_Transient);
			Mesh->SetupAttachment(SceneRoot);
			Mesh->SetMobility(EComponentMobility::Movable);
			Mesh->SetUsingAbsoluteLocation(true);
			Mesh->SetUsingAbsoluteRotation(true);
			Mesh->SetStaticMesh(LoadModule(*Train[Module].Mesh));
			Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
			Mesh->RegisterComponent();
			TramModules.Add(Mesh);
		}
		{
			// its door leaves, shut
			TArray<UStaticMeshComponent*> Modules, Leaves;
			TArray<FVector> Home;
			TArray<float> Slide;
			for (int32 Module = Other.FirstModule; Module < TramModules.Num(); ++Module)
			{
				Modules.Add(TramModules[Module]);
			}
			ATramPawn::MakeDoorLeaves(this, Modules, Leaves, Home, Slide);
			TArray<UTextRenderComponent*> Signs;
			ATramPawn::MakeDestinationSigns(this, Modules, TEXT("17"), ATramPawn::DestinationOfTrack(Track), Signs);
			for (UStaticMeshComponent* Leaf : Leaves)
			{
				OtherTramDoors.Add(Leaf);
			}
		}
		OtherTrams.Add(Other);
	}
}

void ATrampilotTraffic::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);
	if (!Route.IsValid())
	{
		return;
	}
	const float Dt = FMath::Min(DeltaSeconds, 0.1f);
	UpdateOtherTrams(Dt);
	UpdateTramZones();
	UpdateCars(Dt);
	UpdatePeople(Dt);
}

void ATrampilotTraffic::UpdateOtherTrams(float DeltaSeconds)
{
	const TArray<ATramPawn::FTrainModule>& Train = ATramPawn::GetTrain();
	for (FOtherTram& Other : OtherTrams)
	{
		const USplineComponent* Spline = Route->GetTrackSpline(Other.Track);
		if (!Spline)
		{
			continue;
		}
		const double Length = Spline->GetSplineLength();
		const bool bHasStop = Other.NextStop < Route->GetNumStops(Other.Track);
		const double Target = bHasStop ? Route->GetStopDistance(Other.Track, Other.NextStop) : Length - 300.0;
		const double Left = (Target - Other.Distance) / 100.0;   // m
		if (Other.Wait > 0.0)
		{
			Other.Wait -= DeltaSeconds;
			Other.Speed = 0.0;
			if (Other.Wait <= 0.0)
			{
				if (bHasStop)
				{
					++Other.NextStop;
				}
				else
				{
					// end of the section: start again at its beginning
					Other.Distance = ATramPawn::GetTramLength() + 200.0;
					Other.NextStop = 0;
				}
			}
		}
		else
		{
			// keep well behind a tram ahead on the same track (it may stand at the stop this one is making for)
			double Room = Left;
			for (const FOtherTram& Ahead : OtherTrams)
			{
				if (&Ahead != &Other && Ahead.Track == Other.Track && Ahead.Distance > Other.Distance)
				{
					Room = FMath::Min(Room, (Ahead.Distance - ATramPawn::GetTramLength() - 1500.0 - Other.Distance) / 100.0);
				}
			}
			// brake so as to stop at the mark: v^2 = 2 a s
			const double Allowed = FMath::Sqrt(FMath::Max(0.0, 2.0 * 0.9 * (Room - 0.3)));
			const double Wanted = FMath::Min(9.0, Allowed);
			Other.bPulling = Wanted > Other.Speed + 0.3;
			Other.Speed = Wanted > Other.Speed ? FMath::Min(Wanted, Other.Speed + 1.0 * DeltaSeconds) : Wanted;
			Other.Distance += Other.Speed * 100.0 * DeltaSeconds;
			if (Left < 0.5 && Other.Speed < 0.3)
			{
				Other.Wait = bHasStop ? 14.0 : 6.0;
			}
		}
		double Front = Other.Distance;
		for (int32 Module = 0; Module < Train.Num() && Other.FirstModule + Module < TramModules.Num(); ++Module)
		{
			const FVector PFront = Spline->GetLocationAtDistanceAlongSpline(FMath::Clamp(Front, 0.0, Length), ESplineCoordinateSpace::World);
			const FVector PBack = Spline->GetLocationAtDistanceAlongSpline(FMath::Clamp(Front - Train[Module].Length, 0.0, Length), ESplineCoordinateSpace::World);
			Front -= Train[Module].Length + ATramPawn::ModuleGap;
			TramModules[Other.FirstModule + Module]->SetWorldLocationAndRotation((PFront + PBack) * 0.5, (PFront - PBack).GetSafeNormal().Rotation());
		}
	}
}

void ATrampilotTraffic::UpdateTramZones()
{
	TramAhead.Reset();
	TramBody.Reset();
	bTramMoving = false;
	if (!Tram.IsValid())
	{
		for (TActorIterator<ATramPawn> It(GetWorld()); It; ++It)
		{
			Tram = *It;
			break;
		}
	}
	// Body: points along the tram. Ahead: the track in front of it, as far as it travels in five seconds.
	auto Add = [this](int32 Track, double Distance, double Speed)
	{
		const USplineComponent* Spline = Route->GetTrackSpline(Track);
		if (!Spline)
		{
			return;
		}
		const double Length = Spline->GetSplineLength();
		for (double Back = 0.0; Back <= ATramPawn::GetTramLength(); Back += 400.0)
		{
			TramBody.Add(Spline->GetLocationAtDistanceAlongSpline(FMath::Clamp(Distance - Back, 0.0, Length), ESplineCoordinateSpace::World));
		}
		if (Speed > 0.8)
		{
			bTramMoving = true;
			const double Reach = FMath::Max(1500.0, Speed * 500.0);
			for (double Front = 300.0; Front <= Reach && Distance + Front < Length; Front += 300.0)
			{
				TramAhead.Add(Spline->GetLocationAtDistanceAlongSpline(Distance + Front, ESplineCoordinateSpace::World));
			}
		}
	};
	if (Tram.IsValid())
	{
		Add(Tram->GetTrackIndex(), Tram->GetTrackDistance(), Tram->GetSpeedKmh() / 3.6);
	}
	for (const FOtherTram& Other : OtherTrams)
	{
		Add(Other.Track, Other.Distance, Other.Speed);
	}
}

bool ATrampilotTraffic::BlockedByTram(const FVector& Position, const FVector& Forward, double Reach) const
{
	// a tram standing or passing right in front
	for (const FVector& Point : TramBody)
	{
		const FVector To = Point - Position;
		const double Ahead = Dot2D(To, Forward);
		if (Ahead > 0.0 && Ahead < Reach && FMath::Abs(Cross2D(To, Forward)) < 270.0)
		{
			return true;
		}
	}
	if (TramAhead.Num() == 0)
	{
		return false;
	}
	// The track a tram is about to run over: wait in front of it. Whoever is on it already clears it.
	double Nearest = TNumericLimits<double>::Max();
	for (const FVector& Point : TramAhead)
	{
		Nearest = FMath::Min(Nearest, FVector::DistSquared2D(Point, Position));
	}
	if (Nearest < FMath::Square(240.0))
	{
		return false;
	}
	for (const FVector& Point : TramAhead)
	{
		const FVector To = Point - Position;
		const double Ahead = Dot2D(To, Forward);
		if (Ahead > 0.0 && Ahead < Reach && FMath::Abs(Cross2D(To, Forward)) < 320.0)
		{
			return true;
		}
	}
	return false;
}

bool ATrampilotTraffic::BlockedByPerson(const FVector& Position, const FVector& Forward, double Reach) const
{
	// someone on the carriageway right in front: a driver stops (pedestrians on a pavement are further aside)
	for (const FPerson& Person : People)
	{
		const FVector To = Person.Position - Position;
		const double Ahead = Dot2D(To, Forward);
		if (Ahead > 150.0 && Ahead < Reach && FMath::Abs(Cross2D(To, Forward)) < 130.0 && FMath::Abs(To.Z) < 200.0)
		{
			return true;
		}
	}
	return false;
}

int32 ATrampilotTraffic::GetTramsPulling(const FVector& Where, double Reach) const
{
	int32 Count = 0;
	for (const FOtherTram& Other : OtherTrams)
	{
		const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(Other.Track) : nullptr;
		if (Other.bPulling && Spline
			&& FVector::Dist2D(Spline->GetLocationAtDistanceAlongSpline(Other.Distance, ESplineCoordinateSpace::World), Where) < Reach)
		{
			++Count;
		}
	}
	return Count;
}

double ATrampilotTraffic::GetCarNoise(const FVector& Where) const
{
	// tyre and engine noise falls off with the square of the distance; a car at a stand is nearly silent
	double Noise = 0.0;
	for (const FCar& Car : Cars)
	{
		if ((Car.Drive != INDEX_NONE && !Car.bActive) || Car.Speed < 0.5)
		{
			continue;
		}
		const double Metres = FMath::Max(3.0, FVector::Dist(Car.Position, Where) / 100.0);
		Noise += (Car.Speed / 14.0) * (Car.Speed / 14.0) * FMath::Square(6.0 / Metres);
	}
	return FMath::Min(Noise, 1.5);
}

int32 ATrampilotTraffic::GetPeopleBoarding() const
{
	// still getting on, or still getting off (the doors stay open for both)
	int32 Count = PeopleStillInDoorway;
	for (const FPerson& Person : People)
	{
		Count += Person.bWaiting && Person.Board == FPerson::WalksToDoor ? 1 : 0;
	}
	return Count;
}

void ATrampilotTraffic::SpawnSignals()
{
	UStaticMesh* Cylinder = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cylinder.Cylinder"));
	UStaticMesh* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
	UStaticMesh* Sphere = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Sphere.Sphere"));
	UMaterialInterface* Solid = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Materials/M_Solid.M_Solid"));
	if (!Cylinder || !Cube || !Sphere || !Solid || Data.Signals.Num() == 0 || FParse::Param(FCommandLine::Get(), TEXT("NoSignals")))
	{
		Data.TramSignals.Reset();
		return;
	}
	auto Paint = [this, Solid](const FLinearColor& Colour, float Glow)
	{
		UMaterialInstanceDynamic* Material = UMaterialInstanceDynamic::Create(Solid, this);
		Material->SetVectorParameterValue(TEXT("Color"), Glow > 0.0f ? Colour * 0.3f : Colour);
		Material->SetScalarParameterValue(TEXT("Roughness"), 0.5f);
		Material->SetVectorParameterValue(TEXT("Emissive"), Colour);
		Material->SetScalarParameterValue(TEXT("EmissiveStrength"), Glow);
		return Material;
	};
	UMaterialInstanceDynamic* Dark = Paint(FLinearColor(0.02f, 0.02f, 0.022f), 0.0f);
	UMaterialInstanceDynamic* Steel = Paint(FLinearColor(0.20f, 0.21f, 0.21f), 0.0f);
	UMaterialInstanceDynamic* Lit[3] = { Paint(FLinearColor(1.0f, 0.03f, 0.02f), 14.0f), Paint(FLinearColor(1.0f, 0.55f, 0.02f), 14.0f), Paint(FLinearColor(0.05f, 1.0f, 0.25f), 14.0f) };
	auto Add = [this](UStaticMesh* Mesh, UMaterialInterface* Material, const FTransform& Transform)
	{
		UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(this, NAME_None, RF_Transient);
		Part->SetupAttachment(SceneRoot);
		Part->SetStaticMesh(Mesh);
		Part->SetMaterial(0, Material);
		Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Part->SetWorldTransform(Transform);
		Part->RegisterComponent();
		return Part;
	};
	for (const FTrafficData::FSignal& Signal : Data.Signals)
	{
		const FVector Base = ToWorld(Signal.Position);
		const double Angle = FMath::DegreesToRadians(Signal.HeadingDeg);
		const FVector Heading(FMath::Sin(Angle), -FMath::Cos(Angle), 0.0);      // the way the drivers go; north is world -Y
		const FQuat Facing = (-Heading).ToOrientationQuat();                     // the lamps look back at them
		// the basic shapes are 100 cm across
		Add(Cylinder, Steel, FTransform(FQuat::Identity, Base + FVector(0, 0, 160.0), FVector(0.10, 0.10, 3.2)));
		Add(Cube, Dark, FTransform(Facing, Base + FVector(0, 0, 275.0), FVector(0.22, 0.30, 0.92)));
		Add(Cube, Steel, FTransform(Facing, Base + Heading * 12.0 + FVector(0, 0, 275.0), FVector(0.01, 0.50, 1.10)));
		for (int32 Lamp = 0; Lamp < 3; ++Lamp)
		{
			const FVector At = Base - Heading * 11.0 + FVector(0, 0, 305.0 - Lamp * 30.0);
			Add(Sphere, Dark, FTransform(Facing, At + Heading * 1.0, FVector(0.06, 0.21, 0.21)));
			UStaticMeshComponent* Light = Add(Sphere, Lit[Lamp], FTransform(Facing, At, FVector(0.06, 0.20, 0.20)));
			Light->SetCastShadow(false);
			SignalLamps.Add(Light);
			// a visor over each lamp keeps the sun off it
			Add(Cube, Dark, FTransform(Facing, At - Heading * 9.0 + FVector(0, 0, 12.0), FVector(0.18, 0.24, 0.015)));
			for (const double Side : { -12.0, 12.0 })
			{
				const FVector Across(-Heading.Y, Heading.X, 0.0);
				Add(Cube, Dark, FTransform(Facing, At - Heading * 9.0 + Across * Side + FVector(0, 0, 4.0), FVector(0.18, 0.015, 0.16)));
			}
		}
	}
	// Signals for the tram: a black square on a post to the right of the track, with a white bar - across for stop,
	// upright for go.
	UMaterialInstanceDynamic* White = Paint(FLinearColor(1.0f, 0.97f, 0.9f), 10.0f);
	for (int32 Index = Data.TramSignals.Num() - 1; Index >= 0; --Index)
	{
		const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(Data.TramSignals[Index].Track) : nullptr;
		if (!Spline || Data.TramSignals[Index].S * 100.0 > Spline->GetSplineLength())
		{
			Data.TramSignals.RemoveAt(Index);
		}
	}
	for (const FTrafficData::FTramSignal& Signal : Data.TramSignals)
	{
		const USplineComponent* Spline = Route->GetTrackSpline(Signal.Track);
		const FVector At = Spline->GetLocationAtDistanceAlongSpline(Signal.S * 100.0, ESplineCoordinateSpace::World);
		FVector Ahead = Spline->GetDirectionAtDistanceAlongSpline(Signal.S * 100.0, ESplineCoordinateSpace::World);
		Ahead.Z = 0.0;
		Ahead = Ahead.GetSafeNormal();
		const FVector Right(-Ahead.Y, Ahead.X, 0.0);
		const FVector Base = At + Right * 235.0;
		const FQuat Facing = (-Ahead).ToOrientationQuat();
		Add(Cylinder, Steel, FTransform(FQuat::Identity, Base + FVector(0, 0, 150.0), FVector(0.09, 0.09, 3.0)));
		Add(Cube, Dark, FTransform(Facing, Base + FVector(0, 0, 320.0), FVector(0.14, 0.44, 0.44)));
		UStaticMeshComponent* Across = Add(Cube, White, FTransform(Facing, Base - Ahead * 7.5 + FVector(0, 0, 320.0), FVector(0.02, 0.32, 0.07)));
		UStaticMeshComponent* Upright = Add(Cube, White, FTransform(Facing, Base - Ahead * 7.5 + FVector(0, 0, 320.0), FVector(0.02, 0.07, 0.32)));
		Across->SetCastShadow(false);
		Upright->SetCastShadow(false);
		TramSignalBars.Add(Across);
		TramSignalBars.Add(Upright);
	}
	UpdateSignals();
	UE_LOG(LogTrampilot, Display, TEXT("Traffic: %d traffic lights, %d signals for the tram"), Data.Signals.Num(), Data.TramSignals.Num());
}

namespace
{
	/** The colour a light's programme shows at a moment of the loop. */
	TCHAR ColourAt(double Start, const TArray<TPair<double, TCHAR>>& Steps, double LoopTime)
	{
		double Cycle = 0.0;
		for (const TPair<double, TCHAR>& Step : Steps)
		{
			Cycle += Step.Key;
		}
		double Time = FMath::Fmod(Start + LoopTime, FMath::Max(Cycle, 1.0));
		TCHAR Colour = TEXT('r');
		for (const TPair<double, TCHAR>& Step : Steps)
		{
			Colour = Step.Value;
			if (Time < Step.Key)
			{
				break;
			}
			Time -= Step.Key;
		}
		return Colour;
	}
}

bool ATrampilotTraffic::TramSignalShowsStop(int32 Index) const
{
	if (!Data.TramSignals.IsValidIndex(Index))
	{
		return false;
	}
	// Tram priority (as on the VBZ network): a tram announces itself to the signal by a track contact about
	// 120 m before it; the crossing traffic gets its amber and clearance time, then the tram's signal shows go.
	if (SignalRequest.IsValidIndex(Index) && SignalRequest[Index] >= 0.0 && LoopTime - SignalRequest[Index] >= 6.0)
	{
		return false;
	}
	return ColourAt(Data.TramSignals[Index].Start, Data.TramSignals[Index].Steps, LoopTime) != TEXT('g');
}

bool ATrampilotTraffic::GetNextTramSignal(int32 Track, double Distance, double& OutAhead, bool& bOutStop) const
{
	bool bFound = false;
	for (int32 Index = 0; Index < Data.TramSignals.Num(); ++Index)
	{
		const double Ahead = Data.TramSignals[Index].S * 100.0 - Distance;
		if (Data.TramSignals[Index].Track == Track && Ahead >= 0.0 && (!bFound || Ahead < OutAhead))
		{
			bFound = true;
			OutAhead = Ahead;
			bOutStop = TramSignalShowsStop(Index);
		}
	}
	return bFound;
}

void ATrampilotTraffic::UpdateSignalGlow()
{
	// At night and in the wet the signals colour the road in front of them. Four small lights serve the four
	// signals nearest to the camera (one each for all 76 would cost too much); by day they are off.
	if (!Weather.IsValid())
	{
		for (TActorIterator<ATrampilotWeather> It(GetWorld()); It; ++It)
		{
			Weather = *It;
			break;
		}
	}
	const float Night = Weather.IsValid() ? Weather->GetNight() : 0.0f;
	if (SignalGlow.Num() == 0)
	{
		for (int32 Index = 0; Index < 4; ++Index)
		{
			UPointLightComponent* Light = NewObject<UPointLightComponent>(this, MakeUniqueObjectName(this, UPointLightComponent::StaticClass(), TEXT("SignalGlow")), RF_Transient);
			Light->SetupAttachment(SceneRoot);
			Light->SetMobility(EComponentMobility::Movable);
			Light->SetIntensityUnits(ELightUnits::Unitless);
			Light->SetAttenuationRadius(900.0f);
			Light->SetSourceRadius(10.0f);
			Light->SetCastShadows(false);
			Light->SetVisibility(false);
			Light->RegisterComponent();
			SignalGlow.Add(Light);
		}
	}
	const APlayerCameraManager* Camera = UGameplayStatics::GetPlayerCameraManager(this, 0);
	const FVector View = Camera ? Camera->GetCameraLocation() : FVector::ZeroVector;
	TArray<TPair<double, int32>> Near;
	for (int32 Index = 0; Index < Data.Signals.Num() && Index < SignalColour.Num(); ++Index)
	{
		Near.Emplace(FVector::DistSquared(ToWorld(Data.Signals[Index].Position), View), Index);
	}
	Near.Sort([](const TPair<double, int32>& A, const TPair<double, int32>& B) { return A.Key < B.Key; });
	for (int32 Slot = 0; Slot < SignalGlow.Num(); ++Slot)
	{
		UPointLightComponent* Light = SignalGlow[Slot];
		const bool bUse = Night > 0.3f && Near.IsValidIndex(Slot) && Near[Slot].Key < FMath::Square(9000.0);
		Light->SetVisibility(bUse);
		if (!bUse)
		{
			continue;
		}
		const FTrafficData::FSignal& Signal = Data.Signals[Near[Slot].Value];
		const double Angle = FMath::DegreesToRadians(Signal.HeadingDeg);
		const FVector Heading(FMath::Sin(Angle), -FMath::Cos(Angle), 0.0);
		Light->SetWorldLocation(ToWorld(Signal.Position) - Heading * 40.0 + FVector(0, 0, 280.0));
		Light->SetLightColor(SignalColour[Near[Slot].Value]);
		Light->SetIntensity(40.0f * Night);
	}
}

void ATrampilotTraffic::UpdateSignals()
{
	for (int32 Index = 0; Index < Data.TramSignals.Num() && Index * 2 + 1 < TramSignalBars.Num(); ++Index)
	{
		const bool bStop = TramSignalShowsStop(Index);
		if (TramSignalBars[Index * 2]->IsVisible() != bStop)
		{
			TramSignalBars[Index * 2]->SetVisibility(bStop);
		}
		if (TramSignalBars[Index * 2 + 1]->IsVisible() == bStop)
		{
			TramSignalBars[Index * 2 + 1]->SetVisibility(!bStop);
		}
	}
	// trams announcing themselves: the player's and the others, each to the next signal ahead on its track
	if (SignalRequest.Num() != Data.TramSignals.Num())
	{
		SignalRequest.Init(-1.0, Data.TramSignals.Num());
	}
	{
		TArray<TPair<int32, double>> Trams;
		if (Tram.IsValid())
		{
			Trams.Emplace(Tram->GetTrackIndex(), Tram->GetTrackDistance());
		}
		for (const FOtherTram& Other : OtherTrams)
		{
			Trams.Emplace(Other.Track, Other.Distance);
		}
		for (int32 Index = 0; Index < Data.TramSignals.Num(); ++Index)
		{
			const double At = Data.TramSignals[Index].S * 100.0;
			bool bComing = false;
			for (const TPair<int32, double>& Each : Trams)
			{
				const double Ahead = At - Each.Value;
				bComing |= Each.Key == Data.TramSignals[Index].Track && Ahead > -ATramPawn::GetTramLength() && Ahead < 12000.0;
			}
			if (bComing && SignalRequest[Index] < 0.0)
			{
				SignalRequest[Index] = LoopTime;
			}
			else if (!bComing || LoopTime - SignalRequest[Index] > 60.0)
			{
				SignalRequest[Index] = -1.0;          // the tram has passed (or the request timed out)
			}
		}
	}
	// the player's tram running past a signal at stop
	if (Tram.IsValid())
	{
		const double Now = Tram->GetTrackDistance();
		for (int32 Index = 0; Index < Data.TramSignals.Num() && PlayerDistanceBefore >= 0.0; ++Index)
		{
			const double At = Data.TramSignals[Index].S * 100.0;
			if (Data.TramSignals[Index].Track == Tram->GetTrackIndex() && PlayerDistanceBefore < At && Now >= At && TramSignalShowsStop(Index))
			{
				Tram->SignalPassedAtStop();
			}
		}
		PlayerDistanceBefore = Now;
	}
	for (int32 Index = 0; Index < Data.Signals.Num() && Index * 3 + 2 < SignalLamps.Num(); ++Index)
	{
		const FTrafficData::FSignal& Signal = Data.Signals[Index];
		double Cycle = 0.0;
		for (const TPair<double, TCHAR>& Step : Signal.Steps)
		{
			Cycle += Step.Key;
		}
		double Time = FMath::Fmod(Signal.Start + LoopTime, FMath::Max(Cycle, 1.0));
		TCHAR Colour = TEXT('r');
		for (const TPair<double, TCHAR>& Step : Signal.Steps)
		{
			Colour = Step.Value;
			if (Time < Step.Key)
			{
				break;
			}
			Time -= Step.Key;
		}
		const bool bOn[3] = { Colour == TEXT('r') || Colour == TEXT('u'), Colour == TEXT('y') || Colour == TEXT('u'), Colour == TEXT('g') };
		SignalColour.SetNum(Data.Signals.Num());
		SignalColour[Index] = bOn[2] ? FLinearColor(0.15f, 1.0f, 0.45f) : bOn[1] && !bOn[0] ? FLinearColor(1.0f, 0.55f, 0.05f) : FLinearColor(1.0f, 0.08f, 0.04f);
		for (int32 Lamp = 0; Lamp < 3; ++Lamp)
		{
			if (SignalLamps[Index * 3 + Lamp]->IsVisible() != bOn[Lamp])
			{
				SignalLamps[Index * 3 + Lamp]->SetVisibility(bOn[Lamp]);
			}
		}
	}
}

void ATrampilotTraffic::UpdateRecordedCars(float DeltaSeconds)
{
	UpdateSignals();
	if (GetWorld()->GetTimeSeconds() >= NextSignalGlow)
	{
		NextSignalGlow = GetWorld()->GetTimeSeconds() + 0.25;
		UpdateSignalGlow();
	}
	LoopTime += DeltaSeconds;
	if (LoopTime >= Data.DriveLoopSeconds)
	{
		// the recording starts again: everyone back on schedule
		LoopTime = 0.0;
		for (FCar& Car : Cars)
		{
			Car.Delay = 0.0;
			Car.Rate = 1.0;
		}
	}
	for (int32 Index = 0; Index < Cars.Num(); ++Index)
	{
		FCar& Car = Cars[Index];
		const FTrafficData::FDrive& Drive = Data.Drives[Car.Drive];
		const double Clock = LoopTime - Drive.Start - Car.Delay;       // seconds into the drive
		Car.bActive = Clock >= 0.0 && Clock < Drive.Points.Num() - 1;
		UInstancedStaticMeshComponent* Pool = CarInstances.IsValidIndex(NumCarModels + Car.Model) ? CarInstances[NumCarModels + Car.Model].Get() : nullptr;
		if (!Car.bActive)
		{
			if (Car.Instance != INDEX_NONE)
			{
				// off the road: its place in the pool is free again
				CarTransforms[Car.Model][Car.Instance] = Hidden;
				FreeCarSlots[Car.Model].Add(Car.Instance);
				Car.Instance = INDEX_NONE;
			}
			continue;
		}
		if (Car.Instance == INDEX_NONE)
		{
			if (!Pool || FreeCarSlots[Car.Model].Num() == 0)
			{
				Car.bActive = false;        // more cars than places: this one stays away
				continue;
			}
			Car.Instance = FreeCarSlots[Car.Model].Pop();
			SetColours(Pool, Car.Instance, Car.Paint, FLinearColor::Black, 0.0f, 1.0f);
		}
		const int32 Sample = FMath::Clamp(int32(Clock), 0, Drive.Points.Num() - 2);
		const double Blend = Clock - Sample;
		const FVector Before = Car.Position;
		Car.Position = ToWorld(FMath::Lerp(Drive.Points[Sample], Drive.Points[Sample + 1], Blend));
		// a standing car keeps the direction it had: the recording's direction jitters at walking pace
		const float Compass = Drive.CompassDeg[Sample] + FMath::FindDeltaAngleDegrees(Drive.CompassDeg[Sample], Drive.CompassDeg[Sample + 1]) * float(Blend);
		const double Angle = FMath::DegreesToRadians(Compass);
		Car.Forward = FVector(FMath::Sin(Angle), -FMath::Cos(Angle), 0.0);   // north is world -Y
		Car.Speed = DeltaSeconds > 0.0f ? FVector::Dist2D(Before, Car.Position) / 100.0 / DeltaSeconds : 0.0;
		const FRotator Body = CarBody(Car.LastForward, Car.Forward, Car.LastSpeed, Car.Speed, Car.Pitch, Car.Roll, DeltaSeconds);
		UpdateBrakeLamps(Pool, Car.Instance, Car.LastSpeed, Car.Speed, Car.Lamps, DeltaSeconds);
		{
			// Indicators: on from about four seconds before a turn of more than 30 degrees until it is done.
			// The recording knows where the car will go: look ahead in it.
			const int32 Ahead = FMath::Min(Sample + 5, Drive.CompassDeg.Num() - 1);
			const float Change = FMath::FindDeltaAngleDegrees(Drive.CompassDeg[Sample], Drive.CompassDeg[Ahead]);
			const float Wanted = FMath::Abs(Change) > 30.0f ? (Change > 0.0f ? 1.0f : -1.0f) : 0.0f;    // compass grows clockwise: right
			if (Pool && Wanted != Car.Blink)
			{
				Car.Blink = Wanted;
				Pool->SetCustomDataValue(Car.Instance, 4, Wanted, true);
			}
		}
		// the wheels roll by the distance driven (M_CarAlloy turns the rims; wrapped every 100 m)
		Car.Odometer = FMath::Fmod(Car.Odometer + Car.Speed * DeltaSeconds, 100.0);
		if (Pool)
		{
			Pool->SetCustomDataValue(Car.Instance, 5, float(Car.Odometer), true);
		}
		CarTransforms[Car.Model][Car.Instance] = FTransform(Body, Car.Position);

		// Held back by a tram, by someone crossing in front, or by a car that stands in front because of either.
		bool bStop = BlockedByTram(Car.Position, Car.Forward, 900.0 + Car.Speed * 130.0) || BlockedByPerson(Car.Position, Car.Forward, 450.0 + Car.Speed * 90.0);
		for (int32 OtherIndex = 0; OtherIndex < Cars.Num() && !bStop; ++OtherIndex)
		{
			const FCar& Other = Cars[OtherIndex];
			if (OtherIndex == Index || !Other.bActive || Other.Rate > 0.6)
			{
				continue;
			}
			const FVector To = Other.Position - Car.Position;
			const double Ahead = Dot2D(To, Car.Forward);
			bStop = Ahead > 50.0 && Ahead < 300.0 + HalfLength[Car.Model] + HalfLength[Other.Model] && FMath::Abs(Cross2D(To, Car.Forward)) < 170.0 && Dot2D(Other.Forward, Car.Forward) > 0.3;
		}
		Car.Rate = FMath::FInterpConstantTo(Car.Rate, bStop ? 0.0 : 1.0, DeltaSeconds, bStop ? 0.9 : 0.45);
		Car.Delay += (1.0 - Car.Rate) * DeltaSeconds;
	}
	for (int32 Model = 0; Model < NumCarModels; ++Model)
	{
		UInstancedStaticMeshComponent* Instances = CarInstances.IsValidIndex(NumCarModels + Model) ? CarInstances[NumCarModels + Model].Get() : nullptr;
		if (Instances && CarTransforms[Model].Num() > 0)
		{
			Instances->BatchUpdateInstancesTransforms(0, CarTransforms[Model], true, true, false);
		}
	}
}

void ATrampilotTraffic::UpdateCars(float DeltaSeconds)
{
	if (Data.Drives.Num() > 0)
	{
		UpdateRecordedCars(DeltaSeconds);
		return;
	}
	const FTrafficData::FNetwork& Net = Data.Drive;
	for (int32 Index = 0; Index < Cars.Num(); ++Index)
	{
		FCar& Car = Cars[Index];
		const FTrafficData::FEdge* Edge = &Net.Edges[Car.Edge];
		double Limit = Edge->SpeedKmh / 3.6 * 0.82 * Car.Pace;
		const double ToEnd = Car.bForward ? Edge->Length - Car.S : Car.S;
		Limit = FMath::Min(Limit, 3.0 + ToEnd * 0.45);          // slow down for the junction
		bool bStop = BlockedByTram(Car.Position, Car.Forward, 900.0 + Car.Speed * 130.0) || BlockedByPerson(Car.Position, Car.Forward, 450.0 + Car.Speed * 90.0);
		for (int32 OtherIndex = 0; OtherIndex < Cars.Num() && !bStop; ++OtherIndex)
		{
			if (OtherIndex == Index)
			{
				continue;
			}
			const FCar& Other = Cars[OtherIndex];
			const FVector To = Other.Position - Car.Position;
			const double Ahead = Dot2D(To, Car.Forward);
			const double Gap = 250.0 + HalfLength[Car.Model] + HalfLength[Other.Model];     // bumper to bumper about 2.5 m
			if (Ahead > 50.0 && Ahead < Gap + 100.0 + Car.Speed * 110.0 && FMath::Abs(Cross2D(To, Car.Forward)) < 170.0 && Dot2D(Other.Forward, Car.Forward) > 0.3)
			{
				if (Ahead < Gap)
				{
					bStop = true;
				}
				Limit = FMath::Min(Limit, Other.Speed);
			}
		}
		Car.Speed = bStop ? FMath::Max(0.0, Car.Speed - 3.5 * DeltaSeconds)
			: FMath::FInterpConstantTo(Car.Speed, Limit, DeltaSeconds, Car.Speed < Limit ? 1.6 : 2.6);
		UpdateBrakeLamps(CarInstances.IsValidIndex(NumCarModels + Car.Model) ? CarInstances[NumCarModels + Car.Model].Get() : nullptr, Car.Instance,
			Car.LastSpeed, Car.Speed, Car.Lamps, DeltaSeconds);
		Car.S += (Car.bForward ? 1.0 : -1.0) * Car.Speed * DeltaSeconds;
		if (Car.S > Edge->Length || Car.S < 0.0)
		{
			const int32 Node = Car.bForward ? Edge->B : Edge->A;
			const int32 NextEdge = Net.NextEdge(Car.Edge, Node, Car.Seed);
			if (NextEdge == Car.Edge)
			{
				Car.bForward = !Car.bForward;      // dead end at the edge of the built area
				Car.S = FMath::Clamp(Car.S, 0.0, Edge->Length);
			}
			else
			{
				Car.Edge = NextEdge;
				Edge = &Net.Edges[NextEdge];
				Car.bForward = Edge->A == Node;
				Car.S = Car.bForward ? 0.0 : Edge->Length;
			}
		}
		FVector Local, Direction;
		Net.Sample(Car.Edge, Car.S, Car.bForward, Local, Direction);
		const FVector Wanted = FVector(Direction.X, -Direction.Y, 0.0).GetSafeNormal();
		const FVector Right(-Wanted.Y, Wanted.X, 0.0);
		// S is a point that runs ahead on the lane (the right-hand one). The car itself drives towards it and
		// can only turn as tightly as its steering allows, so it rounds corners instead of sliding round them.
		const FVector Lead = ToWorld(Local) + Right * 150.0;
		if (!Car.bPlaced)
		{
			Car.bPlaced = true;
			Car.Forward = Wanted.IsNearlyZero() ? FVector::ForwardVector : Wanted;
			Car.Position = Lead - Car.Forward * LeadDistance;
		}
		FVector ToLead = Lead - Car.Position;
		const double Height = ToLead.Z;
		ToLead.Z = 0.0;
		const double Gap = ToLead.Size();
		// keep the lead point about a car length and a half ahead
		const double Travel = FMath::Clamp(Car.Speed * 100.0 * DeltaSeconds + (Gap - LeadDistance) * FMath::Min(1.0, 3.0 * DeltaSeconds), 0.0, 60.0);
		if (Gap > 1.0 && Travel > 0.0)
		{
			const double MaxTurn = Travel / MinTurnRadius;                     // radians on this stretch
			const double Angle = FMath::Atan2(Cross2D(Car.Forward, ToLead), Dot2D(Car.Forward, ToLead));
			const double Turn = FMath::Clamp(Angle, -MaxTurn, MaxTurn);
			Car.Forward = FVector(Car.Forward.X * FMath::Cos(Turn) - Car.Forward.Y * FMath::Sin(Turn),
				Car.Forward.X * FMath::Sin(Turn) + Car.Forward.Y * FMath::Cos(Turn), 0.0).GetSafeNormal();
			Car.Position += Car.Forward * Travel;
		}
		Car.Position.Z += Height * FMath::Min(1.0, 4.0 * DeltaSeconds);
		CarTransforms[Car.Model][Car.Instance] = FTransform(CarBody(Car.LastForward, Car.Forward, Car.BodySpeed, Car.Speed, Car.Pitch, Car.Roll, DeltaSeconds), Car.Position);
		Car.BodySpeed = Car.Speed;
	}
	for (int32 Model = 0; Model < NumCarModels; ++Model)
	{
		UInstancedStaticMeshComponent* Instances = CarInstances.IsValidIndex(NumCarModels + Model) ? CarInstances[NumCarModels + Model].Get() : nullptr;
		if (Instances && CarTransforms[Model].Num() > 0)
		{
			Instances->BatchUpdateInstancesTransforms(0, CarTransforms[Model], true, true, false);
		}
	}
}

void ATrampilotTraffic::UpdateBoarding(FPerson& Person, float DeltaSeconds, const TArray<FVector>& Doors, bool bDoorsOpen)
{
	Person.Since += DeltaSeconds;
	auto WalkTo = [&Person, DeltaSeconds](const FVector& Target)
	{
		FVector To = Target - Person.Position;
		To.Z = 0.0;
		const double Left = To.Size();
		Person.Speed = Person.Pace;
		const double Step = FMath::Min(Left, Person.Speed * 100.0 * DeltaSeconds);
		if (Left > 1.0)
		{
			Person.Forward = FMath::VInterpNormalRotationTo(Person.Forward, To / Left, DeltaSeconds, 300.0f);
			Person.Position += To / Left * Step;
		}
		Person.Phase = FMath::Fmod(Person.Phase + UE_DOUBLE_TWO_PI * Step / 100.0 / (1.48 * Person.Height), UE_DOUBLE_TWO_PI);
		return Left - Step;
	};
	switch (Person.Board)
	{
	case FPerson::Waits:
		// the doors are open: after a moment's reaction, and once those getting off are out (let them off
		// first), make for the nearest door that is close enough
		if (bDoorsOpen && Person.Since > 0.6 + 2.5 * double((Person.Seed >> 8) & 0xFF) / 255.0 && PeopleStillInDoorway == 0)
		{
			double Best = FMath::Square(2400.0);
			for (const FVector& Door : Doors)
			{
				const double Distance = FVector::DistSquared2D(Door, Person.Position);
				if (Distance < Best)
				{
					Best = Distance;
					Person.Door = Door;
					Person.Board = FPerson::WalksToDoor;
					Person.Since = 0.0;
				}
			}
		}
		else if (!bDoorsOpen)
		{
			Person.Since = 0.0;
		}
		break;
	case FPerson::WalksToDoor:
		if (!bDoorsOpen)
		{
			Person.Board = FPerson::WalksBack;     // too late: the doors have closed
		}
		else if (WalkTo(Person.Door) < 45.0)
		{
			Person.Board = FPerson::Aboard;
			Person.Since = 0.0;
			// the free seat nearest to the door it came in by
			double Nearest = TNumericLimits<double>::Max();
			Person.Seat = INDEX_NONE;
			for (int32 Seat = 0; Seat < TramSeats.Num() && Seat < SeatTaker.Num(); ++Seat)
			{
				const double Distance = FVector::DistSquared(TramSeats[Seat].GetLocation(), Person.Door);
				if (SeatTaker[Seat] == INDEX_NONE && Distance < Nearest)
				{
					Nearest = Distance;
					Person.Seat = Seat;
				}
			}
			if (Person.Seat != INDEX_NONE)
			{
				SeatTaker[Person.Seat] = int32(&Person - People.GetData());
			}
			else
			{
				// no seat: stand in the open space by a door, the nearest free place
				double NearestStand = TNumericLimits<double>::Max();
				for (int32 Stand = 0; Stand < TramStands.Num() && Stand < StandTaker.Num(); ++Stand)
				{
					const double Distance = FVector::DistSquared(TramStands[Stand].GetLocation(), Person.Door);
					if (StandTaker[Stand] == INDEX_NONE && Distance < NearestStand)
					{
						NearestStand = Distance;
						Person.Stand = Stand;
					}
				}
				if (Person.Stand != INDEX_NONE)
				{
					StandTaker[Person.Stand] = int32(&Person - People.GetData());
				}
			}
			UE_LOG(LogTrampilot, Log, TEXT("Traffic: a passenger boarded%s"), Person.Seat != INDEX_NONE ? TEXT(" and sat down") : TEXT(""));
		}
		break;
	case FPerson::Aboard:
		// the stop fills up again once the tram has gone
		if (Person.Seat == INDEX_NONE && Person.Stand == INDEX_NONE && Person.Since > 75.0 && (Doors.Num() == 0 || FVector::DistSquared2D(Doors[0], Person.Home) > FMath::Square(9000.0)))
		{
			if (StandTaker.IsValidIndex(Person.Stand))
			{
				StandTaker[Person.Stand] = INDEX_NONE;
			}
			Person.Stand = INDEX_NONE;
			Person.Board = FPerson::Waits;
			Person.Position = Person.Home;
			Person.Forward = Person.HomeForward;
			Person.Since = 0.0;
		}
		break;
	case FPerson::WalksBack:
		if (WalkTo(Person.Home) < 10.0)
		{
			Person.Board = FPerson::Waits;
			Person.Forward = Person.HomeForward;
			Person.Speed = 0.0;
			Person.Since = 0.0;
		}
		break;
	}
}

void ATrampilotTraffic::LetPassengersOff(const TArray<FVector>& Doors)
{
	// Walkers who are far from the tram, and so out of sight, become the passengers who get off here.
	const FTrafficData::FNetwork& Net = Data.Walk;
	if (Doors.Num() == 0 || Net.Edges.Num() == 0)
	{
		return;
	}
	// the nearest place on the pavement network: where they walk to
	int32 BestEdge = 0;
	double BestS = 0.0, BestSquared = TNumericLimits<double>::Max();
	FVector BestPoint = Doors[0];
	const FVector Centre = (Doors[0] + Doors.Last()) * 0.5;
	for (int32 Edge = 0; Edge < Net.Edges.Num(); ++Edge)
	{
		for (double S = 0.0; S <= Net.Edges[Edge].Length; S += 4.0)
		{
			FVector Local, Direction;
			Net.Sample(Edge, S, true, Local, Direction);
			const FVector World = ToWorld(Local);
			const double Squared = FVector::DistSquared2D(World, Centre);
			// not on the far side of the tram: the doors are on the pavement's side
			if (Squared < BestSquared && FVector::DistSquared2D(World, Doors[0]) > FMath::Square(250.0))
			{
				BestSquared = Squared;
				BestEdge = Edge;
				BestS = S;
				BestPoint = World;
			}
		}
	}
	if (BestSquared > FMath::Square(6000.0))
	{
		return;     // no pavement near: not a stop
	}
	int32 Wanted = 3 + int32(GetWorld()->GetTimeSeconds() * 7.0) % 5;
	int32 Turn = 0;
	// first those who sit in the tram and boarded at an earlier stop: about half of them get off here
	for (FPerson& Person : People)
	{
		const bool bStands = StandTaker.IsValidIndex(Person.Stand) && TramStands.IsValidIndex(Person.Stand);
		if (Person.Board != FPerson::Aboard || (Person.Seat == INDEX_NONE && !bStands) || Person.Since < 30.0 || ((Person.Seed >> 5) + uint32(Person.Since)) % 2u == 0u)
		{
			continue;
		}
		const FVector From = TramSeats.IsValidIndex(Person.Seat) ? TramSeats[Person.Seat].GetLocation() : TramStands[Person.Stand].GetLocation();
		FVector Door = Doors[0];
		for (const FVector& Candidate : Doors)
		{
			if (FVector::DistSquared2D(Candidate, From) < FVector::DistSquared2D(Door, From))
			{
				Door = Candidate;
			}
		}
		if (SeatTaker.IsValidIndex(Person.Seat))
		{
			SeatTaker[Person.Seat] = INDEX_NONE;
		}
		if (bStands)
		{
			StandTaker[Person.Stand] = INDEX_NONE;
		}
		Person.Seat = INDEX_NONE;
		Person.Stand = INDEX_NONE;
		Person.Board = FPerson::Waits;
		Person.bWaiting = false;          // walks like anyone else until it is back at its own stop
		Person.bVisitor = true;
		Person.Since = 0.0;
		Person.bAlighting = true;
		Person.DoorWait = 0.7 + 1.3 * Turn;
		Person.Position = Door;
		Person.Position.Z = BestPoint.Z;
		Person.AlightTo = BestPoint;
		Person.AlightEdge = BestEdge;
		Person.AlightS = BestS;
		Person.Speed = 0.0;
		++Turn;
		--Wanted;
	}
	for (FPerson& Person : People)
	{
		if (Wanted <= 0)
		{
			break;
		}
		if (Person.bWaiting || Person.bAlighting || FVector::DistSquared2D(Person.Position, Centre) < FMath::Square(14000.0))
		{
			continue;
		}
		Person.bAlighting = true;
		Person.DoorWait = 0.7 + 1.3 * Turn;
		Person.Position = Doors[Turn % Doors.Num()];
		Person.Position.Z = BestPoint.Z;
		Person.AlightTo = BestPoint;
		Person.AlightEdge = BestEdge;
		Person.AlightS = BestS;
		Person.Speed = 0.0;
		++Turn;
		--Wanted;
	}
	UE_LOG(LogTrampilot, Log, TEXT("Traffic: %d passengers get off"), Turn);
}

void ATrampilotTraffic::UpdatePeople(float DeltaSeconds)
{
	const FTrafficData::FNetwork& Net = Data.Walk;
	const double Time = GetWorld()->GetTimeSeconds();
	TArray<FVector> Doors;
	const bool bDoorsOpen = Tram.IsValid() && Tram->AreDoorsOpen();
	if (Tram.IsValid())
	{
		Tram->GetDoorPoints(Doors);
		Tram->GetSeats(TramSeats);
		if (SeatTaker.Num() != TramSeats.Num())
		{
			SeatTaker.Init(INDEX_NONE, TramSeats.Num());
		}
		Tram->GetStandingSpots(TramStands);
		if (StandTaker.Num() != TramStands.Num())
		{
			StandTaker.Init(INDEX_NONE, TramStands.Num());
		}
	}
	// those getting off who have not yet stepped out of the door
	PeopleStillInDoorway = 0;
	for (const FPerson& Person : People)
	{
		PeopleStillInDoorway += Person.bAlighting && Person.DoorWait > -1.0 ? 1 : 0;
	}
	if (Tram.IsValid())
	{
		// the tram is heavier with its passengers
		int32 Aboard = 0;
		for (const FPerson& Person : People)
		{
			Aboard += (Person.bWaiting && Person.Board == FPerson::Aboard) ? 1 : 0;
		}
		Tram->SetPassengers(Aboard);
	}
	if (bDoorsOpen && !bDoorsWereOpen)
	{
		LetPassengersOff(Doors);
	}
	bDoorsWereOpen = bDoorsOpen;
	for (int32 Index = 0; Index < People.Num(); ++Index)
	{
		FPerson& Person = People[Index];
		if (Person.bAlighting)
		{
			Person.DoorWait -= DeltaSeconds;
			if (Person.DoorWait > 0.0)
			{
				FPerson Inside = Person;
				Inside.Position.Z -= 100000.0;
				PoseFigure(Inside, Index, Time);
				continue;
			}
			FVector To = Person.AlightTo - Person.Position;
			To.Z = 0.0;
			const double Left = To.Size();
			Person.Speed = Person.Pace;
			const double Step = FMath::Min(Left, Person.Speed * 100.0 * DeltaSeconds);
			if (Left > 1.0)
			{
				Person.Forward = FMath::VInterpNormalRotationTo(Person.Forward, To / Left, DeltaSeconds, 300.0f);
				Person.Position += To / Left * Step;
			}
			Person.Phase = FMath::Fmod(Person.Phase + UE_DOUBLE_TWO_PI * Step / 100.0 / (1.48 * Person.Height), UE_DOUBLE_TWO_PI);
			if (Left - Step < 30.0)
			{
				// on the pavement: an ordinary walker again
				Person.bAlighting = false;
				Person.Edge = Person.AlightEdge;
				Person.S = Person.AlightS;
				Person.bForward = (Person.Seed & 1u) != 0;
			}
			PoseFigure(Person, Index, Time);
			continue;
		}
		if (Person.bVisitor)
		{
			// someone who got off the tram: once the tram is far away, back to waiting at its own stop
			Person.Since += DeltaSeconds;
			if (Person.Since > 60.0 && (Doors.Num() == 0 || FVector::DistSquared2D(Doors[0], Person.Position) > FMath::Square(15000.0)))
			{
				Person.bVisitor = false;
				Person.bWaiting = true;
				Person.Board = FPerson::Waits;
				Person.Position = Person.Home;
				Person.Forward = Person.HomeForward;
				Person.Speed = 0.0;
				Person.Since = 0.0;
				PoseFigure(Person, Index, Time);
				continue;
			}
		}
		if (!Person.bWaiting)
		{
			const FTrafficData::FEdge* Edge = &Net.Edges[Person.Edge];
			const bool bStop = bTramMoving && BlockedByTram(Person.Position, Person.Forward, 420.0);
			Person.Speed = FMath::FInterpConstantTo(Person.Speed, bStop ? 0.0 : Person.Pace, DeltaSeconds, bStop ? 3.0 : 1.5);
			const double Step = Person.Speed * DeltaSeconds;
			Person.S += (Person.bForward ? 1.0 : -1.0) * Step;
			Person.Phase = FMath::Fmod(Person.Phase + UE_DOUBLE_TWO_PI * Step / (1.48 * Person.Height), UE_DOUBLE_TWO_PI);
			if (Person.S > Edge->Length || Person.S < 0.0)
			{
				const int32 Node = Person.bForward ? Edge->B : Edge->A;
				const int32 NextEdge = Net.NextEdge(Person.Edge, Node, Person.Seed);
				if (NextEdge == Person.Edge)
				{
					Person.bForward = !Person.bForward;
					Person.S = FMath::Clamp(Person.S, 0.0, Edge->Length);
				}
				else
				{
					Person.Edge = NextEdge;
					Edge = &Net.Edges[NextEdge];
					Person.bForward = Edge->A == Node;
					Person.S = Person.bForward ? 0.0 : Edge->Length;
				}
			}
			FVector Local, Direction;
			Net.Sample(Person.Edge, Person.S, Person.bForward, Local, Direction);
			const FVector Wanted = FVector(Direction.X, -Direction.Y, 0.0).GetSafeNormal();
			Person.Forward = FMath::VInterpNormalRotationTo(Person.Forward, Wanted.IsNearlyZero() ? Person.Forward : Wanted, DeltaSeconds, 220.0f);
			Person.Forward.Z = 0.0;
			Person.Forward = Person.Forward.GetSafeNormal();
			Person.Position = ToWorld(Local) + FVector(-Wanted.Y, Wanted.X, 0.0) * Person.Side * 100.0;   // keep to the right
		}
		else
		{
			UpdateBoarding(Person, DeltaSeconds, Doors, bDoorsOpen);
			if (Person.Board == FPerson::Aboard && TramSeats.IsValidIndex(Person.Seat))
			{
				PoseFigure(Person, Index, Time, &TramSeats[Person.Seat]);
				continue;
			}
			if (Person.Board == FPerson::Aboard && TramStands.IsValidIndex(Person.Stand))
			{
				// standing by a door, riding along with the tram
				Person.Position = TramStands[Person.Stand].GetLocation();
				Person.Forward = TramStands[Person.Stand].GetUnitAxis(EAxis::X);
				Person.Speed = 0.0;
				PoseFigure(Person, Index, Time);
				continue;
			}
			if (Person.Board == FPerson::Aboard)
			{
				// no seat was free: out of sight inside the tram
				FPerson Inside = Person;
				Inside.Position.Z -= 100000.0;
				PoseFigure(Inside, Index, Time);
				continue;
			}
		}
		PoseFigure(Person, Index, Time);
	}
	for (int32 Index = 0; Index < PartInstances.Num(); ++Index)
	{
		UInstancedStaticMeshComponent* Instances = PartInstances[Index].Get();
		if (Instances && PartTransforms[Index].Num() > 0)
		{
			Instances->BatchUpdateInstancesTransforms(0, PartTransforms[Index], true, true, false);
		}
	}
	UpdateUmbrellas();
	UpdateBags();
}

void ATrampilotTraffic::UpdateBags()
{
	if (!BagInstances || BagTransforms.Num() != People.Num())
	{
		return;
	}
	for (int32 Index = 0; Index < People.Num(); ++Index)
	{
		const FPerson& Person = People[Index];
		const bool bCarries = ((Person.Seed >> 11) % 5u) == 0u && !Person.bPhone && Person.Board != FPerson::Aboard
			&& !Person.bAlighting && Person.Position.Z > -50000.0;
		if (!bCarries)
		{
			BagTransforms[Index] = Hidden;
			continue;
		}
		const FVector F = Person.Forward.IsNearlyZero() ? FVector::ForwardVector : Person.Forward;
		const FVector R(-F.Y, F.X, 0.0);
		// in the left hand, hanging at the side and swinging a little with the stride
		const double Swing = 0.18 * FMath::Min(Person.Speed, 1.6) * FMath::Sin(Person.Phase + UE_DOUBLE_PI);
		const FVector Hand = Person.Position + FVector(0.0, 0.0, 78.0 * Person.Height) - R * 26.0 * Person.Girth + F * Swing * 30.0;
		BagTransforms[Index] = FTransform(FRotationMatrix::MakeFromXZ(F, FVector::UpVector).ToQuat() * FQuat(R, -Swing * 0.5), Hand);
	}
	BagInstances->BatchUpdateInstancesTransforms(0, BagTransforms, true, true, false);
	if (PhoneInstances && PhoneTransforms.Num() == People.Num())
	{
		for (int32 Index = 0; Index < People.Num(); ++Index)
		{
			const FPerson& Person = People[Index];
			if (!Person.bPhone || Person.Position.Z < -50000.0 || (Person.Board == FPerson::Aboard))
			{
				PhoneTransforms[Index] = Hidden;
				continue;
			}
			// placed by PoseFigure, in the hand
		}
		PhoneInstances->BatchUpdateInstancesTransforms(0, PhoneTransforms, true, true, false);
	}
}

void ATrampilotTraffic::UpdateUmbrellas()
{
	if (!UmbrellaInstances || UmbrellaTransforms.Num() != People.Num())
	{
		return;
	}
	if (!Weather.IsValid())
	{
		for (TActorIterator<ATrampilotWeather> It(GetWorld()); It; ++It)
		{
			Weather = *It;
			break;
		}
	}
	const float Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0f;
	bool bAny = false;
	for (int32 Index = 0; Index < People.Num(); ++Index)
	{
		const FPerson& Person = People[Index];
		// in rain three out of four hold one up; nobody does aboard
		const bool bHolds = Wet > 0.2f && (Person.Seed % 4u) != 0u && Person.Board != FPerson::Aboard && !Person.bAlighting;
		FTransform& Umbrella = UmbrellaTransforms[Index];
		if (!bHolds)
		{
			bAny |= !Umbrella.Equals(Hidden);
			Umbrella = Hidden;
			continue;
		}
		bAny = true;
		const FVector F = Person.Forward.IsNearlyZero() ? FVector::ForwardVector : Person.Forward;
		const FVector R(-F.Y, F.X, 0.0);
		// the hand in front of the chest, a little to the right; the umbrella leans into the walk
		const FVector Hand = Person.Position + FVector(0.0, 0.0, 128.0 * Person.Height) + R * 14.0 + F * 18.0;
		const FVector Up = (FVector::UpVector + F * (0.06 + 0.10 * FMath::Min(Person.Speed, 1.5))).GetSafeNormal();
		Umbrella = FTransform(FRotationMatrix::MakeFromZX(Up, F).ToQuat(), Hand);
	}
	if (bAny)
	{
		UmbrellaInstances->BatchUpdateInstancesTransforms(0, UmbrellaTransforms, true, true, false);
	}
}

void ATrampilotTraffic::PoseFigure(const FPerson& Person, int32 Index, double Time, const FTransform* Seat)
{
	// A figure of rigid parts. Each part hangs from its joint along its own -Z, as it was cut from the character
	// standing with its arms at its sides (Tools/build-people.py). The joints' places come from the body's measures.
	if (!Bodies.IsValidIndex(Person.Body) || !PartTransforms.IsValidIndex(Person.Body * NumParts) || !PartTransforms[Person.Body * NumParts].IsValidIndex(Person.Instance))
	{
		return;
	}
	const FBody& B = Bodies[Person.Body];
	const double H = Person.Height;
	const double G = Person.Girth;
	const FVector F = Person.Forward.IsNearlyZero() ? FVector::ForwardVector : Person.Forward;
	const FVector R(-F.Y, F.X, 0.0);
	const FVector U = FVector::UpVector;
	const bool bStanding = Person.bWaiting && (Person.Board == FPerson::Waits || Person.Board == FPerson::Aboard);
	const double Stride = bStanding ? 0.0 : FMath::Clamp(Person.Speed / FMath::Max(Person.Pace, 0.1), 0.0, 1.0);
	// someone waiting shifts a little from foot to foot
	const double Sway = bStanding ? 0.02 * FMath::Sin(Time * 0.5 + (Person.Seed & 0xFF) * 0.1) : 0.0;

	double ThighAngle[2], ShinAngle[2], Reach[2];
	for (int32 Side = 0; Side < 2; ++Side)
	{
		const double Phase = Person.Phase + Side * UE_DOUBLE_PI;
		// the thigh swings like a pendulum; the knee bends while the leg comes forward
		ThighAngle[Side] = 0.46 * Stride * FMath::Sin(Phase) + (Side == 0 ? Sway : -Sway);
		const double Flex = Stride * (0.10 + 0.95 * FMath::Pow(FMath::Max(0.0, FMath::Cos(Phase)), 1.6));
		ShinAngle[Side] = ThighAngle[Side] - Flex;
		Reach[Side] = FMath::Cos(ThighAngle[Side]) * B.Thigh + FMath::Cos(ShinAngle[Side]) * B.Shin;
	}
	// the leg that reaches further down stands on the ground and carries the body
	const FVector Hip = Person.Position + U * FMath::Max(Reach[0], Reach[1]) * H;
	const FVector Pelvis = Hip + U * B.PivotAboveHip * H;
	const double Twist = 0.09 * Stride * FMath::Sin(Person.Phase);
	const FVector Lean = (U + F * (0.01 + 0.03 * Stride) + R * Sway).GetSafeNormal();
	const FVector TrunkFront = F * FMath::Cos(Twist) + R * FMath::Sin(Twist);
	const FVector TrunkRight = R * FMath::Cos(Twist) - F * FMath::Sin(Twist);
	const FVector Wide(G * H, G * H, H);
	const FVector Even(H, H, H);

	auto Along = [&F, &U](double Angle)
	{
		return F * FMath::Sin(Angle) - U * FMath::Cos(Angle);     // a limb swung forwards by Angle from hanging straight down
	};
	const int32 First = Person.Body * NumParts;
	auto Place = [this, First, &Person](int32 Part, const FVector& Location, const FVector& Up, const FVector& Front, const FVector& Scale)
	{
		PartTransforms[First + Part][Person.Instance] = FTransform(FRotationMatrix::MakeFromZX(Up, Front).ToQuat(), Location, Scale);
	};

	if (Seat)
	{
		// Sitting in the tram: thighs level on the cushion, shins down, the back a little reclined, hands in the lap.
		FVector SF = Seat->GetUnitAxis(EAxis::X);
		SF.Z = 0.0;
		SF = SF.GetSafeNormal();
		const FVector SR(-SF.Y, SF.X, 0.0);
		const FVector SeatHip = Seat->GetLocation() + U * 9.0 * H - SF * 14.0;
		const FVector SeatPelvis = SeatHip + U * B.PivotAboveHip * H;
		const FVector Back = (U - SF * 0.10).GetSafeNormal();
		Place(Torso, SeatPelvis, Back, SF, Wide);
		Place(Hips, SeatPelvis, U, SF, Wide);
		Place(Head, SeatPelvis + Back * B.NeckRise * H + SF * B.NeckForward * H, Person.bPhone ? (U + SF * 0.32).GetSafeNormal() : U, SF, Even);
		for (int32 Side = 0; Side < 2; ++Side)
		{
			const double Sign = Side == 0 ? -1.0 : 1.0;
			const FVector HipJoint = SeatHip + SF * B.HipForward * H + SR * Sign * B.HipHalf * H * G;
			const FVector ThighAlong = (SF - U * 0.16 + SR * Sign * 0.06).GetSafeNormal();
			Place(Side == 0 ? ThighL : ThighR, HipJoint, -ThighAlong, U, Wide);
			Place(Side == 0 ? ShinL : ShinR, HipJoint + ThighAlong * B.Thigh * H, (U - SF * 0.10).GetSafeNormal(), SF, Wide);
			const FVector Shoulder = SeatPelvis + Back * B.ShoulderRise * H + SF * B.ShoulderForward * H + SR * Sign * B.ShoulderHalf * H * G;
			const FVector UpperAlong = (SF * 0.22 - U + SR * Sign * FMath::Sin(B.ArmSplay)).GetSafeNormal();
			const FVector LowerAlong = (SF * 0.95 - U * 0.35 - SR * Sign * 0.25).GetSafeNormal();
			Place(Side == 0 ? UpperArmL : UpperArmR, Shoulder, -UpperAlong, SF, Wide);
			Place(Side == 0 ? ForearmL : ForearmR, Shoulder + UpperAlong * B.UpperArm * H, -LowerAlong, U, Wide);
		}
		return;
	}
	Place(Torso, Pelvis, Lean, TrunkFront, Wide);
	Place(Hips, Pelvis, U, F * FMath::Cos(-Twist) + R * FMath::Sin(-Twist), Wide);
	const FVector Neck = Pelvis + Lean * B.NeckRise * H + TrunkFront * B.NeckForward * H;
	// Someone waiting at a stop is not a statue: the head turns now and then to look up the street for the
	// tram, and every half minute or so a glance at the watch on the left wrist (all from the person's seed,
	// so no two do it together).
	const bool bIdle = bStanding && Person.Board == FPerson::Waits && !Person.bPhone;
	const double Own = double(Person.Seed & 0xFFFF) / 65535.0 * 100.0;
	double Look = 0.0;
	bool bWatch = false;
	if (bIdle)
	{
		const double Slow = FMath::Sin(Time * 0.21 + Own) + 0.6 * FMath::Sin(Time * 0.47 + Own * 1.7);
		Look = FMath::Clamp(Slow, -1.0, 1.0) * 0.9 * FMath::SmoothStep(0.25, 0.6, FMath::Abs(Slow));
		bWatch = FMath::Fmod(Time + Own * 3.0, 31.0 + FMath::Fmod(Own, 9.0)) < 2.2;
	}
	const FVector HeadFront = (TrunkFront * FMath::Cos(Look) + TrunkRight * FMath::Sin(Look)).GetSafeNormal();
	const FVector HeadUp = Person.bPhone ? (U + F * 0.32).GetSafeNormal() : bWatch ? (U + F * 0.28 - R * 0.10).GetSafeNormal() : Lean;
	Place(Head, Neck, HeadUp, HeadFront, Even);

	for (int32 Side = 0; Side < 2; ++Side)
	{
		const double Sign = Side == 0 ? -1.0 : 1.0;      // 0 = the person's left
		// legs
		const FVector HipJoint = Hip + F * B.HipForward * H + R * Sign * B.HipHalf * H * G;
		const FVector ThighAlong = Along(ThighAngle[Side]);
		Place(Side == 0 ? ThighL : ThighR, HipJoint, -ThighAlong, F, Wide);
		Place(Side == 0 ? ShinL : ShinR, HipJoint + ThighAlong * B.Thigh * H, -Along(ShinAngle[Side]), F, Wide);
		// arms swing against the legs and hang a little away from the body; someone on the phone holds it up
		// with the right hand
		double Upper = -0.42 * Stride * FMath::Sin(Person.Phase + Side * UE_DOUBLE_PI);
		double Lower = Upper + B.ElbowRest + 0.3 * Stride + FMath::Max(0.0, Upper) * 0.5;
		if (Person.bPhone && Side == 1)
		{
			Upper = 0.22;
			Lower = 1.75;
		}
		if (bWatch && Side == 0)
		{
			Upper = 0.30;          // the left wrist brought up in front of the chest
			Lower = 1.85;
		}
		const FVector Outward = TrunkRight * Sign * FMath::Sin(B.ArmSplay);
		const FVector Shoulder = Pelvis + Lean * B.ShoulderRise * H + TrunkFront * B.ShoulderForward * H + TrunkRight * Sign * B.ShoulderHalf * H * G;
		const FVector UpperAlong = (Along(Upper) + Outward).GetSafeNormal();
		Place(Side == 0 ? UpperArmL : UpperArmR, Shoulder, -UpperAlong, TrunkFront, Wide);
		Place(Side == 0 ? ForearmL : ForearmR, Shoulder + UpperAlong * B.UpperArm * H, -(Along(Lower) + Outward).GetSafeNormal(), TrunkFront, Wide);
		if (Side == 1 && Person.bPhone && PhoneTransforms.IsValidIndex(Index))
		{
			// in the palm, about a forearm and a hand from the elbow, screen up towards the eyes
			const FVector Elbow = Shoulder + UpperAlong * B.UpperArm * H;
			const FVector LowerDir = (Along(Lower) + Outward).GetSafeNormal();
			const FVector Palm = Elbow + LowerDir * 33.0 * H;
			const FVector Length = (LowerDir - TrunkRight * 0.5).GetSafeNormal();
			PhoneTransforms[Index] = FTransform(FRotationMatrix::MakeFromZY(Length, -TrunkFront).ToQuat(), Palm + FVector(0.0, 0.0, 2.0));
		}
	}
}
